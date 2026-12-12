"""Clocked, transaction-level contract for Rasterion's framebuffer arbiter."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from random import Random
from typing import ClassVar

CONTRACT_ID = "rasterion-arbiter"
CONTRACT_VERSION = 1
CHECKER_VERSION = 1
READ, WRITE, REFRESH = 0, 1, 2
SCANOUT, RENDERER, REFRESH_SOURCE = 1, 2, 4
REQUIRED_BINS = (
    "watermark_below", "watermark_equal", "watermark_above", "writes_below_cap",
    "writes_at_cap", "triple_contention", "stall_enter", "stall_release", "consume_refill",
    "busy_reset", "scanout_fallback", "refresh_after_stall", "write_cap_scanout",
)


def _uint(value: int, maximum: int, name: str) -> None:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer between 0 and {maximum}")


@dataclass(frozen=True)
class Parameters:
    watermark: int = 256
    write_cap: int = 32
    contract_id: ClassVar[str] = CONTRACT_ID

    def __post_init__(self) -> None:
        _uint(self.watermark, 65535, "watermark")
        _uint(self.write_cap, 65535, "write_cap")


@dataclass(frozen=True)
class Cycle:
    rst: bool = False
    ready: bool = True
    level: int = 0
    scanout: int | None = None
    length: int = 0
    write: int | None = None
    data: int = 0
    refresh: bool = False

    def __post_init__(self) -> None:
        for name in ("rst", "ready", "refresh"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} must be a boolean")
        _uint(self.level, 65535, "level")
        for name in ("scanout", "write"):
            value = getattr(self, name)
            if value is not None:
                _uint(value, 2**32 - 1, name)
        _uint(self.length, 255, "length")
        _uint(self.data, 65535, "data")
        if self.rst and (self.scanout is not None or self.write is not None or self.refresh):
            raise ValueError("source requests must be inactive during reset")


@dataclass(frozen=True)
class Request:
    operation: int
    address: int = 0
    data: int = 0
    length: int = 0


@dataclass(frozen=True)
class Observation:
    cycle: int
    accepted: int
    consumed: Request | None
    registered: Request | None


@dataclass(frozen=True)
class Mismatch:
    cycle: int
    checker_id: str
    expected: int | Request | None
    observed: int | Request | None


@dataclass
class Scoreboard:
    parameters: Parameters
    queued: Request | None = None
    writes: int = 0
    held_scanout: tuple[int, int] | None = None
    held_write: tuple[int, int] | None = None
    held_refresh: bool = False
    stalled: bool = False

    def sample(self, cycle: int, stimulus: Cycle, coverage: Counter[str]) -> tuple[Observation, str]:
        scanout = None if stimulus.scanout is None else (stimulus.scanout, stimulus.length)
        write = None if stimulus.write is None else (stimulus.write, stimulus.data)
        if stimulus.rst:
            coverage["busy_reset"] += self.queued is not None
            self.queued = self.held_scanout = self.held_write = None
            self.held_refresh = self.stalled = False
            self.writes = 0
            return Observation(cycle, 0, None, None), "reset"
        if (
            (self.held_scanout is not None and self.held_scanout != scanout)
            or (self.held_write is not None and self.held_write != write)
            or (self.held_refresh and not stimulus.refresh)
        ):
            raise ValueError(f"cycle {cycle}: source changed before acceptance")

        stalled = self.queued is not None and not stimulus.ready
        coverage["stall_enter"] += stalled and not self.stalled
        coverage["stall_release"] += self.stalled and stimulus.ready
        coverage["triple_contention"] += scanout is not None and write is not None and stimulus.refresh
        consumed = self.queued if stimulus.ready else None
        accepted = 0
        checker = "stall" if stalled else "arbitration"
        if not stalled:
            at_cap = self.writes >= self.parameters.write_cap
            below = stimulus.level < self.parameters.watermark
            equal = stimulus.level == self.parameters.watermark
            coverage["writes_at_cap" if at_cap else "writes_below_cap"] += 1
            if scanout is not None and write is not None and not stimulus.refresh:
                relation = "below" if below else "equal" if equal else "above"
                coverage[f"watermark_{relation}"] += 1
                checker = f"watermark_{relation}"

            self.queued = None
            if stimulus.refresh:
                accepted, self.queued, checker = REFRESH_SOURCE, Request(REFRESH), "refresh_priority"
                coverage["refresh_after_stall"] += self.stalled
            elif scanout is not None and (below or at_cap or write is None):
                accepted = SCANOUT
                self.queued = Request(READ, scanout[0], length=scanout[1])
                if at_cap and not below and write is not None:
                    checker = "write_cap"
                    coverage["write_cap_scanout"] += 1
                coverage["scanout_fallback"] += not below and not at_cap and write is None
            elif write is not None:
                accepted = RENDERER
                self.queued = Request(WRITE, write[0], data=write[1])

            if accepted == RENDERER:
                self.writes = min(self.writes + 1, self.parameters.write_cap)
            elif accepted:
                self.writes = 0
            coverage["consume_refill"] += consumed is not None and accepted != 0

        self.held_scanout = None if accepted == SCANOUT else scanout
        self.held_write = None if accepted == RENDERER else write
        self.held_refresh = stimulus.refresh and accepted != REFRESH_SOURCE
        self.stalled = stalled
        return Observation(cycle, accepted, consumed, self.queued), checker


def reference_trace(
    transactions: list[Cycle], parameters: Parameters,
) -> tuple[list[tuple[Observation, str]], Counter[str]]:
    if not transactions or not transactions[0].rst:
        raise ValueError("stimulus must start with reset")
    board = Scoreboard(parameters)
    coverage: Counter[str] = Counter()
    trace = [board.sample(index, stimulus, coverage) for index, stimulus in enumerate(transactions)]
    return trace, coverage


def directed(parameters: Parameters, seed: int | None = None) -> list[Cycle]:
    watermark, cap = parameters.watermark, parameters.write_cap
    below, above = max(watermark - 1, 0), min(watermark + 1, 65535)
    # Each step offers new work only if that source has no pending request.
    plan = [
        (True, False, above, False, False, False),
        (False, True, above, False, False, False),
        (False, False, watermark, True, True, False),
        (False, False, below, False, True, True),
        (False, True, below, False, False, False),
        (False, True, below, False, False, False),
        (False, True, above, False, False, False),
        (False, True, above, True, False, False),
        (False, True, above, False, False, False),
    ]
    plan += [(False, True, above, False, True, False)] * (cap + 1)
    plan += [(False, True, above, True, True, False)]
    plan += [(True, False, above, False, False, False)]
    if seed is not None:
        random = Random(seed)
        for index in range(32):
            reset = index == 16
            plan.append((reset, random.random() < 0.7, random.choice((below, watermark, above)),
                         not reset and random.random() < 0.6, not reset and random.random() < 0.6,
                         not reset and random.random() < 0.2))
    board = Scoreboard(parameters)
    coverage: Counter[str] = Counter()
    transactions = []
    for index, (reset, ready, level, offer_scanout, offer_write, offer_refresh) in enumerate(plan):
        scanout = board.held_scanout or ((0x1000 + 8 * index, index % 8 + 1) if offer_scanout else None)
        write = board.held_write or ((0x2000 + 2 * index, (0xBEEF + index) & 0xFFFF) if offer_write else None)
        stimulus = Cycle(
            rst=reset, ready=ready, level=level,
            scanout=scanout[0] if scanout and not reset else None, length=scanout[1] if scanout and not reset else 0,
            write=write[0] if write and not reset else None, data=write[1] if write and not reset else 0,
            refresh=not reset and (board.held_refresh or offer_refresh),
        )
        board.sample(index, stimulus, coverage)
        transactions.append(stimulus)
    return transactions


def render_testbench(transactions: list[Cycle], parameters: Parameters) -> str:
    steps = []
    for index, tx in enumerate(transactions):
        steps.append(f"        step({index}, 1'b{int(tx.rst)}, 1'b{int(tx.ready)}, 16'd{tx.level}, "
                     f"1'b{int(tx.scanout is not None)}, 32'd{tx.scanout or 0}, 8'd{tx.length}, "
                     f"1'b{int(tx.write is not None)}, 32'd{tx.write or 0}, 16'd{tx.data}, 1'b{int(tx.refresh)});")
    return """`timescale 1ns/1ps
module tb;
    bit clk;
    logic rst, scanout_valid, scanout_ready, write_valid, write_ready;
    logic refresh_valid, refresh_ready, memory_valid, memory_ready;
    logic [15:0] read_fifo_level, write_data, memory_write_data;
    logic [31:0] scanout_address, write_address, memory_address;
    logic [7:0] scanout_data_len, memory_data_len;
    logic [1:0] memory_operation;
    framebuffer_arbiter #(.READ_FIFO_LOW_WATER(%d), .MAX_CONSECUTIVE_WRITES(%d)) dut (.*);

    task automatic step(input int cycle, input bit reset, ready, input logic [15:0] level,
                        input bit scan, input logic [31:0] scan_address, input logic [7:0] length,
                        input bit wr, input logic [31:0] wr_address, input logic [15:0] data, input bit refresh);
        logic [2:0] accepted;
        logic consume;
        logic [1:0] consumed_op;
        logic [31:0] consumed_address;
        logic [15:0] consumed_data;
        logic [7:0] consumed_length;
        rst = reset;
        memory_ready = ready;
        read_fifo_level = level;
        scanout_valid = scan;
        scanout_address = scan_address;
        scanout_data_len = length;
        write_valid = wr;
        write_address = wr_address;
        write_data = data;
        refresh_valid = refresh;
        #5;
        accepted = reset ? 3'b0 : {refresh && refresh_ready, wr && write_ready, scan && scanout_ready};
        consume = !reset && memory_valid && ready;
        consumed_op = memory_operation;
        consumed_address = memory_address;
        consumed_data = memory_write_data;
        consumed_length = memory_data_len;
        clk = 1;
        #1;
        $display("ARB %%0d %%0d %%0d %%0d %%0d %%0d %%0d %%0d %%0d %%0d %%0d %%0d", cycle, accepted,
                 consume, consumed_op, consumed_address, consumed_data, consumed_length,
                 memory_valid, memory_operation, memory_address, memory_write_data, memory_data_len);
        #4;
        clk = 0;
    endtask

    initial begin
        $dumpfile("trace.vcd");
        $dumpvars(0, tb);
%s
        $finish;
    end
endmodule
""" % (parameters.watermark, parameters.write_cap, "\n".join(steps))


def parse_observations(stdout: str) -> list[Observation]:
    observations = []
    for line in stdout.splitlines():
        if re.fullmatch(r"ARB(?:\s+[0-9]+){12}", line):
            cycle, accepted, take, op, address, data, length, valid, out_op, out_addr, out_data, out_len = (
                int(field) for field in line.split()[1:]
            )
            observations.append(Observation(cycle, accepted, Request(op, address, data, length) if take else None,
                                            Request(out_op, out_addr, out_data, out_len) if valid else None))
    return observations


def check_observations(transactions: list[Cycle], observations: list[Observation]) -> str | None:
    if [item.cycle for item in observations] != list(range(len(transactions))):
        return "expected exactly one ordered observation per sampled cycle"
    return None


def compare(transactions: list[Cycle], parameters: Parameters, observations: list[Observation]) -> list[Mismatch]:
    trace, _ = reference_trace(transactions, parameters)
    for (expected, reason), observed in zip(trace, observations, strict=True):
        for field, check in (("consumed", "downstream_transaction"), ("accepted", f"{reason}_acceptance"),
                             ("registered", "stall_stability" if reason == "stall" else "registered_request")):
            wanted, got = getattr(expected, field), getattr(observed, field)
            if wanted != got:
                return [Mismatch(expected.cycle, check, wanted, got)]
    return []
