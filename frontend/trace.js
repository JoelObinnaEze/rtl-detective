(() => {
  const byId = (id) => document.getElementById(id);
  const wave = byId("wave");
  const scrub = byId("scrub");
  const main = [
    "controller_address",
    "fifo_write_data",
    "scanout_valid",
    "scanout_ready",
    "controller_read_n",
    "controller_ack",
    "fifo_write_valid",
  ];
  const checkpoints = [
    [4, "Pixel request accepted", "The prefetcher requests pixel 100 in both recordings."],
    [5, "Arbiter handoff", "The arbiter forwards pixel address 100 unchanged. The two paths still agree."],
    [
      6,
      "First mismatch",
      "The injected adapter adds one to the read address. Pixel 100 maps to word 50, but the controller receives 51.",
    ],
    [
      10,
      "First shifted pixels",
      "Four cycles later, the pixel FIFO receives 0xA003A002 instead of 0xA001A000. Each word holds two RGB565 pixels.",
    ],
    [23, "Second read", "The next burst also starts one word ahead. The controller receives 53 instead of 52."],
    [30, "Last FIFO write", "The last pixel pair is shifted too. Both paths still complete the transfer."],
  ];
  let trace,
    keys,
    cycle = 6,
    timer,
    expanded = false,
    loading = false;
  let start = 0,
    span = 16,
    left,
    step;
  const differs = (key, i) => trace.clean[key][i] !== trace.fault[key][i];
  const changed = (i) => keys.filter((key) => differs(key, i));
  const value = (key, v) =>
    key === "fifo_write_data" ? "0x" + v.toString(16).toUpperCase().padStart(8, "0") : String(v);

  function showValues() {
    const diff = changed(cycle);
    const only = byId("diff-only").checked;
    const visible = only ? diff : expanded ? keys : main;
    byId("expand").hidden = only;
    byId("expand").textContent = expanded ? "Show fewer signals" : "Show all " + keys.length + " signals";
    byId("expand").setAttribute("aria-expanded", String(expanded));
    byId("selected").textContent = "Cycle " + cycle;
    const rows = visible.map((key) => {
      const tr = document.createElement("tr");
      if (diff.includes(key)) tr.className = "different";
      for (const text of [key, value(key, trace.clean[key][cycle]), value(key, trace.fault[key][cycle])]) {
        tr.insertCell().textContent = text;
      }
      return tr;
    });
    if (!visible.length) {
      const tr = document.createElement("tr");
      tr.insertCell().textContent = "All captured signals match at this cycle.";
      tr.cells[0].colSpan = 3;
      rows.push(tr);
    }
    byId("values").replaceChildren(...rows);
    const event = checkpoints.find(([i]) => i === cycle);
    byId("event-title").textContent = event?.[1] ?? "Cycle " + cycle;
    byId("insight").textContent =
      event?.[2] ??
      (diff.length
        ? "At cycle " + cycle + " the recordings differ on " + diff.join(" and ") + "."
        : "All " + keys.length + " captured signals agree at cycle " + cycle + ".");
    for (const button of byId("events").children)
      button.setAttribute("aria-pressed", String(+button.value === cycle));
  }

  function draw() {
    // With a missing or stale stylesheet, changing the bitmap can also change
    // the layout size and repeatedly trigger ResizeObserver on HiDPI displays.
    const width = wave.clientWidth;
    if (!trace || !width || width > 1600 || wave.clientHeight < 240 || wave.clientHeight > 360) return;
    const small = width < 650;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const height = wave.clientHeight;
    wave.width = Math.round(width * ratio);
    wave.height = Math.round(height * ratio);
    const ctx = wave.getContext("2d");
    ctx.scale(ratio, ratio);
    const mint = "#65e6c0",
      peach = "#ff9785",
      ink = "#a9bcd2",
      amber = "#ffcc70";
    const rows = [
      ["scanout_valid", "Scan valid"],
      ["scanout_ready", "Scan ready"],
      ["controller_read_n", "Read n"],
      ["controller_address", "Addr · clean", "clean"],
      ["controller_address", "Addr · fault", "fault"],
      ["controller_ack", "Ack"],
      ["fifo_write_valid", "FIFO valid"],
    ];
    left = small ? 112 : 214;
    const count = Math.min(span, trace.cycles);
    step = (width - left - (small ? 9 : 22)) / count;
    const dy = (height - 38) / rows.length;
    const x = (index) => left + (index - start) * step;
    const text = (str, xx, yy, color, align = "left") => {
      ctx.fillStyle = color;
      ctx.textAlign = align;
      ctx.fillText(str, xx, yy);
    };
    const line = (xx, yy, endX, endY, color) => {
      ctx.strokeStyle = color;
      ctx.beginPath();
      ctx.moveTo(xx, yy);
      ctx.lineTo(endX, endY);
      ctx.stroke();
    };
    ctx.font = (small ? "11" : "13") + "px Consolas, monospace";
    ctx.textBaseline = "middle";
    text("CYCLE", small ? 12 : 23, 16, ink);
    const tickGap = Math.max(1, Math.ceil(29 / step));
    for (let i = start; i < start + count; i++) {
      line(x(i), 31, x(i), height, "#29364a");
      if (i % tickGap === 0 && Math.abs(i - cycle) * step > 24) text(i, x(i) + step / 2, 16, ink, "center");
    }
    const cursor = x(cycle) + step / 2;
    ctx.fillStyle = "#ffcc7012";
    ctx.fillRect(x(cycle), 31, step, height - 31);
    rows.forEach(([key, label, source], index) => {
      const y = 33 + dy * (index + 0.5);
      const color = source === "fault" ? peach : mint;
      const values = trace[source || "clean"][key];
      line(0, y - dy / 2, width, y - dy / 2, "#29364a");
      const name = source ? (small ? label : "controller_address") : small ? label : key;
      text(name, small ? 12 : 23, y, source ? color : "#dae5f3");
      if (source) {
        for (let i = start, j; i < start + count; i = j) {
          j = i + 1;
          while (j < start + count && values[j] === values[i]) j++;
          const a = x(i),
            b = x(j),
            notch = Math.min(5, (b - a) / 4);
          ctx.beginPath();
          ctx.moveTo(a, y);
          ctx.lineTo(a + notch, y - 10);
          ctx.lineTo(b - notch, y - 10);
          ctx.lineTo(b, y);
          ctx.lineTo(b - notch, y + 10);
          ctx.lineTo(a + notch, y + 10);
          ctx.closePath();
          ctx.fillStyle = color + "15";
          ctx.fill();
          ctx.strokeStyle = color;
          ctx.stroke();
          if (b - a > ctx.measureText(values[i]).width + 8) text(values[i], (a + b) / 2, y, color, "center");
        }
      } else {
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.7;
        ctx.beginPath();
        for (let i = start; i < start + count; i++) {
          const high = y + (values[i] ? -8 : 8);
          ctx.lineTo(x(i), high);
          ctx.lineTo(x(i + 1), high);
        }
        ctx.stroke();
        ctx.lineWidth = 1;
      }
    });
    ctx.setLineDash([4, 4]);
    line(cursor, 27, cursor, height, amber);
    ctx.setLineDash([]);
    const center = Math.min(width - 17, Math.max(left + 4, cursor));
    ctx.fillStyle = amber;
    ctx.fillRect(center - 15, 5, 30, 22);
    text(cycle, center, 16, "#1b2230", "center");
  }

  function select(i, center = false) {
    cycle = Math.max(0, Math.min(trace.cycles - 1, i));
    if (center || cycle < start || cycle >= start + span)
      start = Math.min(trace.cycles - span, Math.max(0, cycle - Math.floor(span / 2)));
    scrub.value = cycle;
    byId("position").textContent = "Cycle " + cycle + " / " + (trace.cycles - 1);
    byId("back").disabled = cycle === 0;
    byId("next").disabled = cycle === trace.cycles - 1;
    byId("in").disabled = span <= 4;
    byId("out").disabled = span === trace.cycles;
    showValues();
    draw();
  }
  function pause() {
    clearInterval(timer);
    timer = null;
    byId("play").setAttribute("aria-label", "Play");
    byId("play").title = "Play";
    byId("play-icon").setAttribute("d", "m6 4 13 8-13 8Z");
  }
  function jump(i, center = false) {
    pause();
    select(i, center);
  }
  byId("back").onclick = () => jump(cycle - 1);
  byId("next").onclick = () => jump(cycle + 1);
  byId("play").onclick = () => {
    if (timer) return pause();
    if (cycle === trace.cycles - 1) select(0);
    byId("play").setAttribute("aria-label", "Pause");
    byId("play").title = "Pause";
    byId("play-icon").setAttribute("d", "M8 5v14M16 5v14");
    timer = setInterval(() => {
      select(cycle + 1);
      if (cycle === trace.cycles - 1) pause();
    }, 500);
  };
  for (const id of ["out", "fit", "in"])
    byId(id).onclick = () => {
      span =
        id === "fit"
          ? trace.cycles
          : id === "in"
            ? Math.max(4, Math.floor(span / 2))
            : Math.min(trace.cycles, span * 2);
      jump(cycle, true);
    };
  byId("mismatch").onclick = () => {
    for (let n = 1; n <= trace.cycles; n++) {
      const i = (cycle + n) % trace.cycles;
      if (changed(i).some((k) => !differs(k, i - 1) || trace.fault[k][i] !== trace.fault[k][i - 1]))
        return jump(i, true);
    }
  };
  scrub.oninput = () => jump(+scrub.value);
  wave.onclick = (e) => {
    if (e.offsetX >= left) jump(start + Math.min(span - 1, Math.floor((e.offsetX - left) / step)));
  };
  byId("diff-only").onchange = showValues;
  byId("expand").onclick = () => {
    expanded = !expanded;
    showValues();
  };
  byId("export").onclick = () => {
    const lines = ["capture,cycle," + keys.join(",")];
    for (const mode of ["clean", "fault"]) {
      for (let i = 0; i < trace.cycles; i++)
        lines.push([mode, i, ...keys.map((k) => value(k, trace[mode][k][i]))].join(","));
    }
    const link = document.createElement("a");
    link.download = "rasterion-seed-42.csv";
    link.href = URL.createObjectURL(new Blob([lines.join("\r\n")], { type: "text/csv" }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  for (const [i, title] of checkpoints) {
    const button = document.createElement("button");
    const stamp = document.createElement("code");
    stamp.textContent = "C" + String(i).padStart(2, "0");
    button.value = i;
    button.append(stamp, title);
    button.onclick = () => jump(i, true);
    byId("events").append(button);
  }

  async function load() {
    if (loading || trace) return;
    loading = true;
    byId("retry").hidden = true;
    try {
      const response = await fetch(document.documentElement.dataset.apiOrigin ? "./rasterion.json" : "/api/captures/rasterion");
      if (!response.ok) throw new Error();
      trace = await response.json();
      keys = Object.keys(trace.clean);
      scrub.max = trace.cycles - 1;
      byId("trace-state").hidden = true;
      byId("viewer").hidden = false;
      byId("export").disabled = false;
      if (wave.clientWidth < 650) span = 8;
      select(cycle, true);
    } catch {
      trace = null;
      byId("trace-state").textContent =
        "Could not open the saved recording. Live verification is available separately.";
      byId("retry").hidden = false;
    } finally {
      loading = false;
    }
  }
  byId("retry").onclick = load;
  new ResizeObserver(draw).observe(wave);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) pause();
  });
  window.addEventListener("hashchange", () => {
    if (byId("trace-view").hidden) pause();
    else load();
  });
  if (!byId("trace-view").hidden) load();
})();
