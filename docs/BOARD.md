# Rasterion on the Tang Nano 20K

On December 12, 2026, the clean and fault images each matched their own Verilator trace on **all 38 sampled cycles** of seed 42. The fault adds one to the SDRAM read word address in a test copy of the adapter. It shifts the first pair of RGB565 pixels by two pixels. The trace first diverges at the controller command, four cycles before the bad FIFO write.

| Cycle | Observed boundary | Clean | Injected fault |
|---:|---|---|---|
| 4 | Prefetch request accepted, pixel address | 100 | 100 |
| 5 | Arbiter delivers pixel address | 100 | 100 |
| 6 | First controller read, word address | 50 | 51 |
| 10 | First pixel FIFO write | `0xA001A000` | `0xA003A002` |
| 23 | Second controller read, word address | 52 | 53 |
| 30 | Last pixel FIFO write | `0xA007A006` | `0xA009A008` |

Both captures contain four FIFO writes and three renderer write commits, at cycles 18, 22 and 36. See the [capture report](../benchmark/examples/tang-nano-20k/report.json) for all words, timestamps, stimulus delays, file hashes and bitstream SHA-256 values.

## What ran on hardware

The [board top](../benchmark/board/tang_read_path.sv) instantiates the pinned Rasterion prefetcher, write queue with synchronous FIFO, arbiter and SDRAM pixel adapter from revision `6c326ffa6f8ea3d423ebe5f2a2eacbd335ca2d58`. It applies the [subsystem test](CONSUMERS.md) schedule at 27 MHz after 128 reset edges. The refresh sink and controller timing are specific to seed 42. The synthesized controller model derives response pixels from the actual command address and advances once per beat. The experiment covers the RTL through the pixel FIFO write interface. Physical SDRAM, display output and the historical underflow remain unverified by this run.

Gowin V1.9.11.03 Education (81398) targeted `GW2AR-LV18QN88C8/I7`, ID `0x0000081B`. Both routed images had zero reported setup and hold violations under the 37.037 ns constraint. Gowin warned about generic clock routing on the pin 4 input (PR1014). The results apply to these builds and this clock.

| Image | Source tag | SRAM user code | Raw observation |
|---|---|---|---|
| Clean | `b65e407e` | `0x0000F59E` | [UART bytes](../benchmark/examples/tang-nano-20k/clean/uart.bin) |
| Fault | `8c9df268` | `0x00000A58` | [UART bytes](../benchmark/examples/tang-nano-20k/fault/uart.bin) |

The board sent the snapshots over pin 69 at 115200 8N1 on COM4. Each 24-byte big-endian record carries `RT`, a four-byte source tag, the cycle number, two bytes of flags, three 24-bit addresses, the command length, the FIFO word and the byte mask. The [decoder](../backend/verification/board.py) synchronizes at cycle zero, requires two identical consecutive frames, checks every cycle and compares the fields against the VCD just before each active rising edge. Invalid FIFO data is normalized to zero. The top retains the low 24 bits of the arbiter address, sufficient for this schedule.

## Replay offline

Use the repository's Python dependencies and Verilator 5.050, GNU Make and a C++ compiler. Use a new output directory for each run.

```sh
python -m backend.verification.board --replay benchmark/examples/tang-nano-20k --artifacts artifacts/tang-replay
```

This reruns the upstream and paired simulations, verifies the source and UART hashes, decodes both recordings and writes `replay.json` with differences by cycle. It requires neither a board nor Gowin. The recorded image hashes identify the originals. Replay does not regenerate or authenticate those images.

## Capture a new pair

On Windows, connect one Tang Nano 20K, close serial terminals and select the onboard FTDI channel B. The measured setup used the [Sipeed UART pinout](https://github.com/sipeed/TangNano-20K-example/tree/main/uart), Gowin cable 1 at 2.5 MHz and pyserial 3.5. After the serial bridge initially returned no data, restarting the onboard debugger restored reception. Confirm any existing volatile design can be discarded before running this command.

```powershell
uv run --no-project --with pyserial==3.5 --with vcdvcd==2.6.0 python -m backend.verification.board --artifacts artifacts/tang-final --port COM4
```

Pass `--gowin` for an installation outside `C:/Gowin/Gowin_V1.9.11.03_Education_x64`. The runner checks the simulation, builds both images, checks timing and programs **volatile SRAM only**. It verifies each user code, saves the UART bytes and decoded observations, then requests reload from existing flash even if capture fails. It never writes flash. On the measured board the user code read `0x00008896` both before the pair and after reload. Reload restores the flash boot image and discards any earlier SRAM-only configuration.
