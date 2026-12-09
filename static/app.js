/* PolyScribe front end.
 *
 * Three jobs:
 *   1. Capture speech and turn it into live text, by whichever route the server
 *      says it supports (recognition in the browser, or audio streamed to a
 *      server-side Whisper model).
 *   2. Colour text by script, so a code-mixed line shows its mixing.
 *   3. Run the transcript history: search, sort, page, edit, delete.
 */

(() => {
  "use strict";

  // ---------------------------------------------------------------- elements

  const el = (id) => document.getElementById(id);

  const ui = {
    engineDot: document.querySelector(".engine-dot"),
    engineLabel: el("engine-label"),
    prompt: el("prompt"),
    lines: el("lines"),
    interim: el("interim"),
    record: el("record"),
    recordLabel: el("record-label"),
    language: el("language"),
    meter: el("meter-canvas"),
    notice: el("notice"),
    search: el("search"),
    sort: el("sort"),
    rows: el("rows"),
    empty: el("empty"),
    pager: el("pager"),
    prev: el("prev"),
    next: el("next"),
    range: el("range"),
    statLines: el("stat-lines"),
    statWords: el("stat-words"),
    statSessions: el("stat-sessions"),
    statMixed: el("stat-mixed"),
    rowTemplate: el("row-template"),
  };

  // ------------------------------------------------------------------ script
  // Mirrors app/core/text.py. Kept in step deliberately: the server owns the
  // stored label, and this is only for painting what the user is looking at.

  const SCRIPTS = [
    ["devanagari", [[0x0900, 0x097f], [0xa8e0, 0xa8ff]]],
    ["latin", [[0x0041, 0x005a], [0x0061, 0x007a], [0x00c0, 0x024f]]],
    ["kannada", [[0x0c80, 0x0cff]]],
    ["tamil", [[0x0b80, 0x0bff]]],
    ["telugu", [[0x0c00, 0x0c7f]]],
    ["bengali", [[0x0980, 0x09ff]]],
    ["gurmukhi", [[0x0a00, 0x0a7f]]],
    ["gujarati", [[0x0a80, 0x0aff]]],
    ["arabic", [[0x0600, 0x06ff], [0x0750, 0x077f]]],
  ];

  const WARM = new Set(["devanagari", "kannada", "tamil", "telugu", "bengali", "gurmukhi", "gujarati"]);

  function scriptOf(char) {
    const code = char.codePointAt(0);
    for (const [name, ranges] of SCRIPTS) {
      for (const [low, high] of ranges) {
        if (code >= low && code <= high) return name;
      }
    }
    return null;
  }

  /** CSS class for a script: Devanagari warm, Latin cool, anything else third. */
  function classFor(script) {
    if (script === null) return "s-plain";
    if (script === "devanagari") return "s-devanagari";
    if (script === "latin") return "s-latin";
    return "s-other";
  }

  /**
   * Split text into spans of consecutive same-script characters.
   *
   * Returns a fragment rather than an HTML string: the text comes from a speech
   * engine and from the database, and building nodes keeps it text rather than
   * markup regardless of what is in it.
   */
  function paint(text) {
    const fragment = document.createDocumentFragment();
    let runClass = null;
    let run = "";

    const flush = () => {
      if (!run) return;
      const span = document.createElement("span");
      span.className = runClass;
      span.textContent = run;
      fragment.appendChild(span);
      run = "";
    };

    for (const char of text) {
      const cls = classFor(scriptOf(char));
      if (cls !== runClass) {
        flush();
        runClass = cls;
      }
      run += char;
    }
    flush();
    return fragment;
  }

  /** Share of each script in a string, for the history's gutter bar. */
  function profile(text) {
    const counts = new Map();
    let total = 0;
    for (const char of text) {
      const script = scriptOf(char);
      if (!script) continue;
      counts.set(script, (counts.get(script) || 0) + 1);
      total += 1;
    }
    if (!total) return [];
    return [...counts.entries()]
      .map(([script, n]) => [script, n / total])
      .sort((a, b) => b[1] - a[1]);
  }

  const COLOURS = {
    devanagari: "var(--deva)",
    latin: "var(--latin)",
  };

  function colourFor(script) {
    if (COLOURS[script]) return COLOURS[script];
    return WARM.has(script) ? "var(--deva)" : "var(--other)";
  }

  /** Paint the gutter bar: solid for one script, split for a mixed line. */
  function barStyle(text) {
    const shares = profile(text).filter(([, share]) => share >= 0.12);
    if (shares.length === 0) return "var(--faint)";
    if (shares.length === 1) return colourFor(shares[0][0]);

    // Stops proportional to each script's share, so the bar reads as a ratio.
    let position = 0;
    const stops = [];
    for (const [script, share] of shares) {
      const colour = colourFor(script);
      stops.push(`${colour} ${(position * 100).toFixed(1)}%`);
      position += share;
      stops.push(`${colour} ${(position * 100).toFixed(1)}%`);
    }
    return `linear-gradient(to bottom, ${stops.join(", ")})`;
  }

  // ------------------------------------------------------------------ notices

  let noticeTimer = null;

  function notify(message, kind = "error", persist = false) {
    clearTimeout(noticeTimer);
    ui.notice.textContent = message;
    ui.notice.dataset.kind = kind;
    ui.notice.hidden = false;
    if (!persist) {
      noticeTimer = setTimeout(() => {
        ui.notice.hidden = true;
      }, 7000);
    }
  }

  function clearNotice() {
    clearTimeout(noticeTimer);
    ui.notice.hidden = true;
  }

  function setEngine(state, label) {
    ui.engineDot.dataset.state = state;
    ui.engineLabel.textContent = label;
  }

  // ------------------------------------------------------------------- meter
  // An amplitude trace. It exists to answer "is this thing hearing me", which
  // is the first question anyone has when a transcript stays empty.

  const meter = {
    ctx: ui.meter.getContext("2d"),
    analyser: null,
    buffer: null,
    frame: null,
    history: [],

    attach(stream, audioContext) {
      this.analyser = audioContext.createAnalyser();
      this.analyser.fftSize = 1024;
      this.buffer = new Float32Array(this.analyser.fftSize);
      audioContext.createMediaStreamSource(stream).connect(this.analyser);
      this.history = [];
      this.draw();
    },

    detach() {
      cancelAnimationFrame(this.frame);
      this.frame = null;
      this.analyser = null;
      this.history = [];
      this.clear();
    },

    /** Match the canvas to its CSS box, so the height can change with the
     *  breakpoint without the drawing code knowing about it. */
    size() {
      const ratio = window.devicePixelRatio || 1;
      const width = ui.meter.clientWidth || 300;
      const height = ui.meter.clientHeight || 48;
      if (
        ui.meter.width !== Math.round(width * ratio) ||
        ui.meter.height !== Math.round(height * ratio)
      ) {
        ui.meter.width = Math.round(width * ratio);
        ui.meter.height = Math.round(height * ratio);
        this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      }
      return { width, height };
    },

    /**
     * Resting state: the same bars the live trace uses, at their minimum.
     * Drawing a single flat rule here instead would read as a stray hairline
     * rather than an instrument waiting for sound.
     */
    clear() {
      const { width, height } = this.size();
      this.ctx.clearRect(0, 0, width, height);
      const bars = Math.max(24, Math.floor(width / 5));
      const step = width / bars;
      const mid = height / 2;
      this.ctx.fillStyle = "rgba(140, 163, 158, 0.22)";
      for (let i = 0; i < bars; i += 1) {
        this.ctx.fillRect(i * step, mid - 1, Math.max(1.5, step - 1.5), 2);
      }
    },

    draw() {
      if (!this.analyser) return;
      const { width, height } = this.size();

      this.analyser.getFloatTimeDomainData(this.buffer);
      let sum = 0;
      for (let i = 0; i < this.buffer.length; i += 1) sum += this.buffer[i] ** 2;
      const level = Math.min(1, Math.sqrt(sum / this.buffer.length) * 4.5);

      const bars = Math.max(24, Math.floor(width / 5));
      this.history.push(level);
      while (this.history.length > bars) this.history.shift();

      this.ctx.clearRect(0, 0, width, height);
      const mid = height / 2;
      const step = width / bars;

      for (let i = 0; i < this.history.length; i += 1) {
        const value = this.history[i];
        const bar = Math.max(1, value * (height - 6));
        const x = i * step;
        // Quiet frames stay grey; audible ones take the warm accent, so the eye
        // can see speech against room noise.
        this.ctx.fillStyle = value > 0.06 ? "rgba(242, 180, 92, 0.85)" : "rgba(140, 163, 158, 0.3)";
        this.ctx.fillRect(x, mid - bar / 2, Math.max(1.5, step - 1.5), bar);
      }

      this.frame = requestAnimationFrame(() => this.draw());
    },
  };

  // -------------------------------------------------------------------- socket

  function socketUrl() {
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    return `${scheme}//${location.host}/ws/transcribe`;
  }

  // -------------------------------------------------------------- live display

  const live = {
    finals: [],

    reset() {
      this.finals = [];
      ui.lines.replaceChildren();
      this.setInterim("");
      ui.prompt.hidden = false;
    },

    addFinal(text) {
      ui.prompt.hidden = true;
      const p = document.createElement("p");
      p.appendChild(paint(text));
      ui.lines.appendChild(p);
      this.finals.push(text);

      // Keep the stage from growing without limit during a long sitting; the
      // history below is the permanent record.
      while (ui.lines.childElementCount > 6) ui.lines.removeChild(ui.lines.firstElementChild);
    },

    setInterim(text) {
      if (!text) {
        ui.interim.hidden = true;
        ui.interim.replaceChildren();
        return;
      }
      ui.prompt.hidden = true;
      ui.interim.hidden = false;
      ui.interim.replaceChildren(paint(text));
    },
  };

  // ------------------------------------------------------------------ recorder

  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  const PCM_WORKLET = `
    class PCMProcessor extends AudioWorkletProcessor {
      process(inputs) {
        const channel = inputs[0] && inputs[0][0];
        if (channel && channel.length) {
          const out = new Int16Array(channel.length);
          for (let i = 0; i < channel.length; i += 1) {
            const s = Math.max(-1, Math.min(1, channel[i]));
            out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
          }
          this.port.postMessage(out.buffer, [out.buffer]);
        }
        return true;
      }
    }
    registerProcessor('pcm-processor', PCMProcessor);
  `;

  const recorder = {
    engine: null,
    socket: null,
    recognition: null,
    stream: null,
    audioContext: null,
    worklet: null,
    recording: false,
    stopping: false,
    restartOnEnd: false,

    async loadEngine() {
      const response = await fetch("/api/engine");
      if (!response.ok) throw new Error("engine unavailable");
      this.engine = await response.json();
      return this.engine;
    },

    /** True when this browser can do what the configured backend needs. */
    capability() {
      if (!navigator.mediaDevices || !window.AudioContext) {
        return { ok: false, why: "This browser has no microphone access. Chrome, Edge, or Safari will work." };
      }
      if (!this.engine.sends_audio && !SpeechRecognition) {
        return {
          ok: false,
          why:
            "This server transcribes in the browser, and this browser has no speech recognition. " +
            "Chrome or Edge will work, or run the server with STT_BACKEND=whisper.",
        };
      }
      return { ok: true };
    },

    async start() {
      clearNotice();
      this.stopping = false;

      try {
        this.socket = new WebSocket(socketUrl());
        this.socket.binaryType = "arraybuffer";
        await new Promise((resolve, reject) => {
          this.socket.onopen = resolve;
          this.socket.onerror = () => reject(new Error("could not reach the server"));
        });
      } catch (error) {
        notify("Could not reach the transcription service. Check that the server is running.");
        this.teardown();
        return;
      }

      this.socket.onmessage = (event) => this.onMessage(event);
      this.socket.onclose = () => {
        if (this.recording) {
          notify("The transcription service disconnected. Anything already saved is in the history.");
          this.stop();
        }
      };

      this.socket.send(
        JSON.stringify({ type: "start", language: ui.language.value })
      );

      try {
        if (this.engine.sends_audio) {
          await this.startAudioCapture();
        } else {
          await this.startBrowserRecognition();
        }
      } catch (error) {
        notify(micMessage(error));
        this.teardown();
        return;
      }

      this.recording = true;
      live.reset();
      ui.record.setAttribute("aria-pressed", "true");
      ui.recordLabel.textContent = "Stop";
      ui.language.disabled = true;
      setEngine("live", this.engine.sends_audio ? "listening — whisper" : "listening — browser");
    },

    /** Recognition in the browser: we receive text and forward it. */
    async startBrowserRecognition() {
      // A separate microphone stream purely so the amplitude trace works; the
      // Web Speech API opens its own and does not expose it.
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      this.audioContext = new AudioContext();
      meter.attach(this.stream, this.audioContext);

      const recognition = new SpeechRecognition();
      recognition.continuous = true;
      recognition.interimResults = true;
      recognition.lang = ui.language.value;

      recognition.onresult = (event) => {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          const text = result[0].transcript;
          if (result.isFinal) {
            this.send({ type: "text", text, is_final: true });
          } else {
            interim += text;
          }
        }
        if (interim) this.send({ type: "text", text: interim, is_final: false });
      };

      recognition.onerror = (event) => {
        if (event.error === "no-speech" || event.error === "aborted") return;
        if (event.error === "not-allowed" || event.error === "service-not-allowed") {
          notify("Microphone access was blocked. Allow it in the address bar and press record again.");
          this.stop();
          return;
        }
        if (event.error === "network") {
          notify("Browser speech recognition needs a network connection and could not reach its service.");
          this.stop();
          return;
        }
        notify(`Speech recognition stopped: ${event.error}.`);
      };

      // Chrome ends the session after a stretch of silence even in continuous
      // mode, so a long sitting means restarting it until the user says stop.
      recognition.onend = () => {
        if (this.restartOnEnd && this.recording) {
          try {
            recognition.start();
          } catch (error) {
            /* already restarting */
          }
        }
      };

      this.recognition = recognition;
      this.restartOnEnd = true;
      recognition.start();
    },

    /** Server-side Whisper: we capture PCM and stream it up. */
    async startAudioCapture() {
      const rate = this.engine.sample_rate || 16000;
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      // Asking the context for the model's rate avoids resampling by hand.
      // Browsers that refuse the hint fall back to decimation below.
      try {
        this.audioContext = new AudioContext({ sampleRate: rate });
      } catch (error) {
        this.audioContext = new AudioContext();
      }

      meter.attach(this.stream, this.audioContext);

      const moduleUrl = URL.createObjectURL(
        new Blob([PCM_WORKLET], { type: "application/javascript" })
      );
      await this.audioContext.audioWorklet.addModule(moduleUrl);
      URL.revokeObjectURL(moduleUrl);

      const source = this.audioContext.createMediaStreamSource(this.stream);
      const node = new AudioWorkletNode(this.audioContext, "pcm-processor");

      const ratio = this.audioContext.sampleRate / rate;
      node.port.onmessage = (event) => {
        let buffer = event.data;
        if (ratio > 1.01) buffer = decimate(buffer, ratio);
        if (this.socket && this.socket.readyState === WebSocket.OPEN) {
          this.socket.send(buffer);
        }
      };

      source.connect(node);
      // A zero-gain sink keeps the graph pulling audio without echoing it back
      // through the speakers.
      const sink = this.audioContext.createGain();
      sink.gain.value = 0;
      node.connect(sink).connect(this.audioContext.destination);
      this.worklet = node;
    },

    send(message) {
      if (this.socket && this.socket.readyState === WebSocket.OPEN) {
        this.socket.send(JSON.stringify(message));
      }
    },

    onMessage(event) {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (error) {
        return;
      }

      if (message.type === "interim") {
        live.setInterim(message.text);
        return;
      }

      if (message.type === "final") {
        live.setInterim("");
        live.addFinal(message.transcript.text);
        history.prepend(message.transcript);
        return;
      }

      if (message.type === "error") {
        notify(message.message, "error", message.fatal === true);
        if (message.fatal) this.stop();
        return;
      }

      if (message.type === "closed") {
        this.teardown();
      }
    },

    stop() {
      if (this.stopping) return;
      this.stopping = true;
      this.restartOnEnd = false;

      if (this.recognition) {
        try {
          this.recognition.stop();
        } catch (error) {
          /* already stopped */
        }
      }

      // "stop" asks the server to commit the tail; teardown happens when it
      // answers, so the last phrase is not cut off.
      if (this.socket && this.socket.readyState === WebSocket.OPEN) {
        this.send({ type: "stop" });
        setTimeout(() => this.teardown(), 2500);
      } else {
        this.teardown();
      }
    },

    teardown() {
      this.recording = false;
      this.stopping = false;
      this.restartOnEnd = false;

      meter.detach();

      if (this.worklet) {
        try {
          this.worklet.disconnect();
        } catch (error) {
          /* already disconnected */
        }
        this.worklet = null;
      }
      if (this.stream) {
        this.stream.getTracks().forEach((track) => track.stop());
        this.stream = null;
      }
      if (this.audioContext) {
        this.audioContext.close().catch(() => {});
        this.audioContext = null;
      }
      if (this.socket) {
        if (this.socket.readyState === WebSocket.OPEN) this.socket.close();
        this.socket = null;
      }
      this.recognition = null;

      live.setInterim("");
      ui.record.setAttribute("aria-pressed", "false");
      ui.recordLabel.textContent = "Record";
      ui.language.disabled = false;
      if (this.engine) {
        setEngine("ready", `${this.engine.backend} engine ready`);
      }
      history.refresh();
    },
  };

  /** Drop samples to reach the target rate when the context would not take a hint. */
  function decimate(buffer, ratio) {
    const input = new Int16Array(buffer);
    const length = Math.floor(input.length / ratio);
    const output = new Int16Array(length);
    for (let i = 0; i < length; i += 1) output[i] = input[Math.floor(i * ratio)];
    return output.buffer;
  }

  function micMessage(error) {
    if (error && (error.name === "NotAllowedError" || error.name === "SecurityError")) {
      return "Microphone access was denied. Allow it in the address bar, then press record again.";
    }
    if (error && error.name === "NotFoundError") {
      return "No microphone was found. Connect one and press record again.";
    }
    if (location.protocol !== "https:" && location.hostname !== "localhost") {
      return "Microphones need a secure connection. Open this page over HTTPS or on localhost.";
    }
    return "Could not start the microphone. Check that no other application is using it.";
  }

  // ------------------------------------------------------------------- history

  const PAGE_SIZE = 20;

  const history = {
    offset: 0,
    total: 0,
    searchTimer: null,

    params() {
      const [sortBy, order] = ui.sort.value.split(":");
      const params = new URLSearchParams({
        limit: String(PAGE_SIZE),
        offset: String(this.offset),
        sort_by: sortBy,
        order,
      });
      const search = ui.search.value.trim();
      if (search) params.set("search", search);
      return params;
    },

    async refresh() {
      try {
        const [listResponse, statsResponse] = await Promise.all([
          fetch(`/api/transcripts?${this.params()}`),
          fetch("/api/transcripts/stats"),
        ]);
        if (!listResponse.ok) throw new Error("list failed");

        const page = await listResponse.json();
        this.total = page.total;
        this.render(page.items);

        if (statsResponse.ok) this.renderStats(await statsResponse.json());
      } catch (error) {
        notify("Could not load the transcript history. The server may be restarting.");
      }
    },

    renderStats(stats) {
      ui.statLines.textContent = stats.total_transcripts.toLocaleString();
      ui.statWords.textContent = stats.total_words.toLocaleString();
      ui.statSessions.textContent = stats.sessions.toLocaleString();
      ui.statMixed.textContent = (stats.by_language.mixed || 0).toLocaleString();
    },

    render(items) {
      ui.rows.replaceChildren();
      for (const item of items) ui.rows.appendChild(this.row(item));

      const searching = ui.search.value.trim().length > 0;
      ui.empty.hidden = items.length > 0;
      ui.empty.textContent = searching
        ? "No transcript matches that search."
        : "Nothing recorded yet. The first line you speak lands here.";

      ui.pager.hidden = this.total <= PAGE_SIZE;
      ui.prev.disabled = this.offset === 0;
      ui.next.disabled = this.offset + PAGE_SIZE >= this.total;
      const first = this.total === 0 ? 0 : this.offset + 1;
      const last = Math.min(this.offset + PAGE_SIZE, this.total);
      ui.range.textContent = `${first}–${last} of ${this.total}`;
    },

    /** Put a line straight onto the list as it arrives, without a refetch. */
    prepend(transcript) {
      const onFirstPage = this.offset === 0;
      const sortedNewestFirst = ui.sort.value === "created_at:desc";
      const notSearching = ui.search.value.trim() === "";
      if (!onFirstPage || !sortedNewestFirst || !notSearching) return;

      const row = this.row(transcript);
      row.dataset.new = "true";
      ui.rows.prepend(row);
      ui.empty.hidden = true;
      while (ui.rows.childElementCount > PAGE_SIZE) ui.rows.lastElementChild.remove();

      this.total += 1;
      ui.statLines.textContent = this.total.toLocaleString();
    },

    row(item) {
      const node = ui.rowTemplate.content.firstElementChild.cloneNode(true);
      node.dataset.id = String(item.id);

      const bar = node.querySelector(".bar");
      bar.style.background = barStyle(item.text);

      const textNode = node.querySelector(".row-text");
      textNode.replaceChildren(paint(item.text));

      const time = node.querySelector("time");
      const stamp = new Date(item.created_at);
      time.dateTime = item.created_at;
      time.textContent = stamp.toLocaleString(undefined, {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });

      node.querySelector(".row-lang").textContent = describe(item);
      node.querySelector(".row-words").textContent =
        item.word_count === 1 ? "1 word" : `${item.word_count} words`;

      const editArea = node.querySelector(".row-edit");
      const buttons = {
        edit: node.querySelector(".act-edit"),
        save: node.querySelector(".act-save"),
        cancel: node.querySelector(".act-cancel"),
        remove: node.querySelector(".act-delete"),
      };

      const setEditing = (editing) => {
        textNode.hidden = editing;
        editArea.hidden = !editing;
        buttons.edit.hidden = editing;
        buttons.save.hidden = !editing;
        buttons.cancel.hidden = !editing;
        buttons.remove.hidden = editing;
        if (editing) {
          editArea.value = item.text;
          editArea.focus();
          editArea.style.height = `${editArea.scrollHeight}px`;
        }
      };

      buttons.edit.addEventListener("click", () => setEditing(true));
      buttons.cancel.addEventListener("click", () => setEditing(false));

      buttons.save.addEventListener("click", async () => {
        const text = editArea.value.trim();
        if (!text) {
          notify("A transcript cannot be empty. Delete it instead if it is not wanted.");
          return;
        }
        if (text === item.text) {
          setEditing(false);
          return;
        }
        node.dataset.pending = "true";
        try {
          const response = await fetch(`/api/transcripts/${item.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text }),
          });
          if (!response.ok) throw new Error("patch failed");
          const updated = await response.json();
          node.replaceWith(this.row(updated));
        } catch (error) {
          notify("Could not save that edit. Nothing was changed.");
          node.dataset.pending = "false";
        }
      });

      editArea.addEventListener("keydown", (event) => {
        if (event.key === "Escape") setEditing(false);
        if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) buttons.save.click();
      });

      buttons.remove.addEventListener("click", async () => {
        node.dataset.pending = "true";
        try {
          const response = await fetch(`/api/transcripts/${item.id}`, { method: "DELETE" });
          if (!response.ok && response.status !== 404) throw new Error("delete failed");
          await this.refresh();
        } catch (error) {
          notify("Could not delete that transcript. It is still in the list.");
          node.dataset.pending = "false";
        }
      });

      return node;
    },
  };

  /** Human wording for a row's script label and locale. */
  function describe(item) {
    const names = {
      mixed: "code-mixed",
      devanagari: "Devanagari",
      latin: "Latin",
      kannada: "Kannada",
      tamil: "Tamil",
      telugu: "Telugu",
      bengali: "Bengali",
      gurmukhi: "Gurmukhi",
      gujarati: "Gujarati",
      arabic: "Arabic",
      und: "no letters",
    };
    const label = names[item.language] || item.language;
    return item.locale ? `${label}, heard as ${item.locale}` : label;
  }

  // -------------------------------------------------------------------- wiring

  ui.record.addEventListener("click", () => {
    if (recorder.recording) recorder.stop();
    else recorder.start();
  });

  ui.search.addEventListener("input", () => {
    clearTimeout(history.searchTimer);
    history.searchTimer = setTimeout(() => {
      history.offset = 0;
      history.refresh();
    }, 250);
  });

  ui.sort.addEventListener("change", () => {
    history.offset = 0;
    history.refresh();
  });

  ui.prev.addEventListener("click", () => {
    history.offset = Math.max(0, history.offset - PAGE_SIZE);
    history.refresh();
  });

  ui.next.addEventListener("click", () => {
    history.offset += PAGE_SIZE;
    history.refresh();
  });

  window.addEventListener("resize", () => {
    if (!recorder.recording) meter.clear();
  });

  // Spacebar starts and stops, as long as the user is not typing into a field.
  window.addEventListener("keydown", (event) => {
    if (event.code !== "Space" || event.target.closest("input, textarea, select, button")) return;
    event.preventDefault();
    if (recorder.recording) recorder.stop();
    else recorder.start();
  });

  // A handle for the console. Useful when checking how a particular sentence
  // paints, or re-rendering the list after poking the API by hand, without
  // needing a microphone.
  window.polyscribe = { live, history, paint, recorder };

  // --------------------------------------------------------------------- boot

  (async () => {
    meter.clear();
    history.refresh();

    try {
      const engine = await recorder.loadEngine();
      const capability = recorder.capability();
      if (!capability.ok) {
        setEngine("broken", "unsupported browser");
        ui.record.disabled = true;
        notify(capability.why, "info", true);
        return;
      }
      setEngine("ready", `${engine.backend} engine ready`);
    } catch (error) {
      setEngine("broken", "engine unreachable");
      ui.record.disabled = true;
      notify("Could not reach the server to find out which transcription engine is running.", "error", true);
    }
  })();
})();
