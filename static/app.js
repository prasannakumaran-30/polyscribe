/* PolyScribe front end.
 *
 *   1. capture speech and turn it into live text, by whichever route the
 *      server says it supports
 *   2. colour text by script, so a code-mixed line shows its mixing
 *   3. run the transcript history: search, sort, page, edit, delete
 *
 * Motion primitives and the adaptive rem grid live in motion.js.
 */

(() => {
  "use strict";

  const { Spring, onTick, hoverSpring, canHover } = window.Motion;
  const el = (id) => document.getElementById(id);

  const ui = {
    chipDot: document.querySelector(".chip-dot"),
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
    specimen: el("specimen"),
    specimenLabel: el("specimen-label"),
    rowTemplate: el("row-template"),
    sittings: el("sittings"),
    sittingsEmpty: el("sittings-empty"),
    sittingTemplate: el("sitting-template"),
    notesHint: el("notes-hint"),
    reader: el("reader"),
    readerTitle: el("reader-title"),
    readerMeta: el("reader-meta"),
    readerSummary: el("reader-summary"),
    readerTerms: el("reader-terms"),
    readerBody: el("reader-body"),
    readerCopy: el("reader-copy"),
    readerClose: el("reader-close"),
  };

  // ────────────────────────────── script colour ───────────────────────────
  // Mirrors app/core/text.py. The server owns the stored label; this is only
  // for painting what the reader is looking at.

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
  const MIN_SHARE = 0.12;

  function scriptOf(char) {
    const code = char.codePointAt(0);
    for (const [name, ranges] of SCRIPTS) {
      for (const [low, high] of ranges) if (code >= low && code <= high) return name;
    }
    return null;
  }

  function classFor(script) {
    if (script === null) return "s-plain";
    if (script === "devanagari") return "s-devanagari";
    if (script === "latin") return "s-latin";
    return "s-other";
  }

  /**
   * Split text into spans of consecutive same-script characters.
   *
   * Builds nodes rather than an HTML string: this text comes from a speech
   * engine and from the database, so it stays text whatever is in it.
   */
  const RUN_CLASS = {
    devanagari: "s-devanagari",
    latin: "s-latin",
    "english-in-devanagari": "s-english-deva",
    plain: "s-plain",
  };

  /**
   * Render the runs the server worked out.
   *
   * Preferred over painting here, because the client can see Unicode blocks
   * but cannot know that "वांट" is the English *want* without carrying the
   * lexicon too — and two copies of a lexicon drift apart.
   */
  function renderRuns(runs) {
    const fragment = document.createDocumentFragment();
    for (const run of runs) {
      const span = document.createElement("span");
      span.className = RUN_CLASS[run.kind] || "s-other";
      span.textContent = run.text;
      if (run.english) {
        // The reader can see it is marked; this says what it was read as.
        span.title = `English: ${run.english}`;
      }
      fragment.appendChild(span);
    }
    return fragment;
  }

  /** Script painting from Unicode blocks alone, for text with no analysis. */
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

  function colourFor(script) {
    if (script === "devanagari") return "var(--deva)";
    if (script === "latin") return "var(--latin)";
    return WARM.has(script) ? "var(--deva)" : "var(--other)";
  }

  /**
   * Solid for one language, split in proportion for a code-mixed line.
   *
   * Built from the server's runs so a line whose English was transliterated
   * into Devanagari shows the same split as one where it stayed in Latin —
   * the bar reports the languages spoken, not the scripts used to write them.
   */
  function barStyle(runs, fallbackText) {
    if (!runs || !runs.length) {
      const shares = profile(fallbackText || "").filter(([, s]) => s >= MIN_SHARE);
      if (!shares.length) return "var(--faint)";
      return colourFor(shares[0][0]);
    }

    const weight = new Map();
    let total = 0;
    for (const run of runs) {
      const letters = [...run.text].filter((c) => scriptOf(c) !== null).length;
      if (!letters) continue;
      const colour =
        run.kind === "english-in-devanagari" || run.kind === "latin"
          ? "var(--latin)"
          : colourFor(run.kind);
      weight.set(colour, (weight.get(colour) || 0) + letters);
      total += letters;
    }
    if (!total) return "var(--faint)";

    const parts = [...weight.entries()].filter(([, n]) => n / total >= MIN_SHARE);
    if (parts.length <= 1) return parts.length ? parts[0][0] : "var(--faint)";

    let position = 0;
    const stops = [];
    for (const [colour, n] of parts) {
      stops.push(`${colour} ${(position * 100).toFixed(1)}%`);
      position += n / total;
      stops.push(`${colour} ${(position * 100).toFixed(1)}%`);
    }
    return `linear-gradient(to bottom, ${stops.join(", ")})`;
  }

  function describeScripts(text) {
    const shares = profile(text).filter(([, share]) => share >= MIN_SHARE);
    if (shares.length === 0) return "no letters";
    if (shares.length >= 2) return "code-mixed";
    return shares[0][0];
  }

  // ─────────────────────────────── notices ────────────────────────────────

  let noticeTimer = null;

  function notify(message, kind = "error", persist = false) {
    clearTimeout(noticeTimer);
    ui.notice.textContent = message;
    ui.notice.dataset.kind = kind;
    ui.notice.hidden = false;
    if (!persist) noticeTimer = setTimeout(() => { ui.notice.hidden = true; }, 7000);
  }

  function clearNotice() {
    clearTimeout(noticeTimer);
    ui.notice.hidden = true;
  }

  function setEngine(state, label) {
    ui.chipDot.dataset.state = state;
    ui.engineLabel.textContent = label;
  }

  // ──────────────────────────────── meter ─────────────────────────────────
  // Answers the first question anyone has when a transcript stays empty:
  // is this thing hearing me.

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

    size() {
      const ratio = window.devicePixelRatio || 1;
      const width = ui.meter.clientWidth || 300;
      const height = ui.meter.clientHeight || 44;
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

    /** At rest, the same bars at their minimum. A flat rule would read as a
     *  stray hairline rather than an instrument waiting for sound. */
    clear() {
      const { width, height } = this.size();
      this.ctx.clearRect(0, 0, width, height);
      const bars = Math.max(20, Math.floor(width / 6));
      const step = width / bars;
      const mid = height / 2;
      this.ctx.fillStyle = "rgba(141, 152, 171, 0.3)";
      for (let i = 0; i < bars; i += 1) {
        this.ctx.fillRect(i * step, mid - 1, Math.max(1.5, step - 2), 2);
      }
    },

    draw() {
      if (!this.analyser) return;
      const { width, height } = this.size();

      this.analyser.getFloatTimeDomainData(this.buffer);
      let sum = 0;
      for (let i = 0; i < this.buffer.length; i += 1) sum += this.buffer[i] ** 2;
      const level = Math.min(1, Math.sqrt(sum / this.buffer.length) * 4.5);

      const bars = Math.max(20, Math.floor(width / 6));
      this.history.push(level);
      while (this.history.length > bars) this.history.shift();

      this.ctx.clearRect(0, 0, width, height);
      const mid = height / 2;
      const step = width / bars;

      for (let i = 0; i < this.history.length; i += 1) {
        const value = this.history[i];
        const bar = Math.max(2, value * (height - 6));
        this.ctx.fillStyle = value > 0.06 ? "#a3510a" : "rgba(141, 152, 171, 0.3)";
        this.ctx.fillRect(i * step, mid - bar / 2, Math.max(1.5, step - 2), bar);
      }

      this.frame = requestAnimationFrame(() => this.draw());
    },
  };

  // ───────────────────────────── live display ─────────────────────────────

  const live = {
    reset() {
      ui.lines.replaceChildren();
      this.setInterim("");
      ui.prompt.hidden = false;
    },

    addFinal(text, runs) {
      ui.prompt.hidden = true;
      const p = document.createElement("p");
      p.appendChild(runs ? renderRuns(runs) : paint(text));
      ui.lines.appendChild(p);
      while (ui.lines.childElementCount > 6) ui.lines.removeChild(ui.lines.firstElementChild);
    },

    setInterim(text, runs) {
      if (!text) {
        ui.interim.hidden = true;
        ui.interim.replaceChildren();
        return;
      }
      ui.prompt.hidden = true;
      ui.interim.hidden = false;
      ui.interim.replaceChildren(runs ? renderRuns(runs) : paint(text));
    },
  };

  // ──────────────────────────────── recorder ──────────────────────────────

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

  function socketUrl() {
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    return `${scheme}//${location.host}/ws/transcribe`;
  }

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

    capability() {
      if (!navigator.mediaDevices || !window.AudioContext) {
        return { ok: false, why: "This browser has no microphone access. Chrome, Edge or Safari will work." };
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
          this.socket.onerror = () => reject(new Error("unreachable"));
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

      this.socket.send(JSON.stringify({ type: "start", language: ui.language.value }));

      try {
        if (this.engine.sends_audio) await this.startAudioCapture();
        else await this.startBrowserRecognition();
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
      // A separate microphone stream purely for the amplitude trace; the Web
      // Speech API opens its own and does not expose it.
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
          if (result.isFinal) this.send({ type: "text", text: result[0].transcript, is_final: true });
          else interim += result[0].transcript;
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
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });

      // Asking the context for the model's rate avoids resampling by hand.
      try {
        this.audioContext = new AudioContext({ sampleRate: rate });
      } catch (error) {
        this.audioContext = new AudioContext();
      }

      meter.attach(this.stream, this.audioContext);

      const moduleUrl = URL.createObjectURL(new Blob([PCM_WORKLET], { type: "application/javascript" }));
      await this.audioContext.audioWorklet.addModule(moduleUrl);
      URL.revokeObjectURL(moduleUrl);

      const source = this.audioContext.createMediaStreamSource(this.stream);
      const node = new AudioWorkletNode(this.audioContext, "pcm-processor");
      const ratio = this.audioContext.sampleRate / rate;

      node.port.onmessage = (event) => {
        let buffer = event.data;
        if (ratio > 1.01) buffer = decimate(buffer, ratio);
        if (this.socket && this.socket.readyState === WebSocket.OPEN) this.socket.send(buffer);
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
        live.setInterim(message.text, message.segments);
        return;
      }
      if (message.type === "final") {
        live.setInterim("");
        live.addFinal(message.transcript.text, message.transcript.segments);
        history.prepend(message.transcript);
        return;
      }
      if (message.type === "error") {
        notify(message.message, "error", message.fatal === true);
        if (message.fatal) this.stop();
        return;
      }
      if (message.type === "closed") this.teardown();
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

      // "stop" asks the server to commit the tail; teardown waits for its
      // answer so the last phrase is not cut off.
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
      if (this.engine) setEngine("ready", `${this.engine.backend} engine ready`);
      history.refresh();
      notes.refresh();
    },
  };

  /** Drop samples to reach the target rate when the context refused the hint. */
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

  // ──────────────────────────────── history ───────────────────────────────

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

    /** Put a line onto the list as it arrives, without a refetch. */
    prepend(transcript) {
      const onFirstPage = this.offset === 0;
      const newestFirst = ui.sort.value === "created_at:desc";
      const notSearching = ui.search.value.trim() === "";
      if (!onFirstPage || !newestFirst || !notSearching) return;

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

      node.querySelector(".bar").style.background = barStyle(item.segments, item.text);

      const textNode = node.querySelector(".row-text");
      textNode.replaceChildren(
        item.segments ? renderRuns(item.segments) : paint(item.text)
      );

      const time = node.querySelector("time");
      time.dateTime = item.created_at;
      time.textContent = new Date(item.created_at).toLocaleString(undefined, {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });

      node.querySelector(".row-lang").textContent = describeRow(item);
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
          node.replaceWith(this.row(await response.json()));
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
          notes.refresh();
        } catch (error) {
          notify("Could not delete that transcript. It is still in the list.");
          node.dataset.pending = "false";
        }
      });

      return node;
    },
  };

  const SCRIPT_NAMES = {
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

  function describeRow(item) {
    const label = SCRIPT_NAMES[item.language] || item.language;
    return item.locale ? `${label}, heard as ${item.locale}` : label;
  }

  // ───────────────────────────── lecture notes ────────────────────────────
  // Each recording sitting can be sent to the server, which asks an LLM for
  // study notes and stores them. The list shows every sitting; the reader
  // shows one set of notes at a time.

  const notes = {
    enabled: false,
    open: null,

    async refresh() {
      let body;
      try {
        const response = await fetch("/api/sessions?limit=20");
        if (!response.ok) throw new Error("sessions failed");
        body = await response.json();
      } catch (error) {
        return; // the history panel already reports a server that is down
      }
      this.enabled = body.notes_enabled;
      ui.notesHint.textContent = this.enabled
        ? "Each recording can be turned into study notes: a summary, key terms and headings."
        : "Notes are off on this server. Set LLM_API_KEY to turn them on.";

      ui.sittings.replaceChildren(...body.items.map((item) => this.sitting(item)));
      ui.sittingsEmpty.hidden = body.items.length > 0;
    },

    sitting(item) {
      const node = ui.sittingTemplate.content.firstElementChild.cloneNode(true);
      node.dataset.session = item.session_id;

      node.querySelector(".sitting-title").textContent =
        item.notes_title || (item.preview ? `“${item.preview}”` : "Untitled recording");

      const time = node.querySelector("time");
      time.dateTime = item.started_at;
      time.textContent = new Date(item.started_at).toLocaleString(undefined, {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });
      node.querySelector(".sitting-size").textContent =
        `${item.lines} ${item.lines === 1 ? "line" : "lines"}, ${item.words} words`;

      const state = node.querySelector(".sitting-state");
      if (item.notes_stale) state.textContent = "notes out of date";
      else if (item.has_notes) state.textContent = "notes ready";

      const make = node.querySelector(".act-make");
      const view = node.querySelector(".act-view");
      make.textContent = item.has_notes ? "Redo notes" : "Make notes";
      make.hidden = !this.enabled;
      view.hidden = !item.has_notes;

      make.addEventListener("click", () => this.make(item.session_id, node, make));
      view.addEventListener("click", () => this.show(item.session_id));
      return node;
    },

    async make(sessionId, node, button) {
      const label = button.textContent;
      button.textContent = "Writing notes…";
      node.dataset.pending = "true";
      try {
        const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/notes`, {
          method: "POST",
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(body.detail || "Could not write notes for that recording.");
        this.render(body);
        await this.refresh();
      } catch (error) {
        notify(error.message);
        button.textContent = label;
        node.dataset.pending = "false";
      }
    },

    async show(sessionId) {
      try {
        const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/notes`);
        if (!response.ok) throw new Error("missing");
        this.render(await response.json());
      } catch (error) {
        notify("Could not open those notes. They may have been deleted.");
      }
    },

    render(note) {
      this.open = note;
      ui.readerTitle.textContent = note.title;
      ui.readerMeta.textContent =
        `Written by ${note.model} from ${note.source_lines} lines, ` +
        new Date(note.updated_at).toLocaleString(undefined, {
          day: "numeric",
          month: "short",
          hour: "2-digit",
          minute: "2-digit",
        });
      ui.readerSummary.textContent = note.summary;
      ui.readerTerms.replaceChildren(
        ...note.key_terms.map((term) => {
          const li = document.createElement("li");
          li.textContent = term;
          return li;
        })
      );
      ui.readerBody.replaceChildren(renderMarkdown(note.notes));
      ui.reader.hidden = false;
      ui.reader.scrollIntoView({ behavior: "smooth", block: "start" });
    },

    asText(note) {
      const terms = note.key_terms.length ? `\n\nKey terms: ${note.key_terms.join(", ")}` : "";
      return `# ${note.title}\n\n${note.summary}${terms}\n\n${note.notes}\n`;
    },
  };

  ui.readerClose.addEventListener("click", () => {
    ui.reader.hidden = true;
    notes.open = null;
  });

  ui.readerCopy.addEventListener("click", async () => {
    if (!notes.open) return;
    try {
      await navigator.clipboard.writeText(notes.asText(notes.open));
      ui.readerCopy.textContent = "Copied";
      setTimeout(() => (ui.readerCopy.textContent = "Copy"), 1500);
    } catch (error) {
      notify("The browser would not allow copying. Select the notes and copy them by hand.");
    }
  });

  /**
   * A small Markdown renderer for the shapes the model is asked for: headings,
   * bullet and numbered lists, paragraphs, **bold** and `code`. Everything is
   * built with textContent, never innerHTML, so a model reply can never inject
   * markup into the page.
   */
  function renderMarkdown(source) {
    const root = document.createDocumentFragment();
    let list = null;

    const inline = (parent, text) => {
      const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
      let last = 0;
      for (const match of text.matchAll(pattern)) {
        if (match.index > last) parent.append(text.slice(last, match.index));
        const token = match[0];
        const node = document.createElement(token.startsWith("**") ? "strong" : "code");
        node.textContent = token.startsWith("**") ? token.slice(2, -2) : token.slice(1, -1);
        parent.append(node);
        last = match.index + token.length;
      }
      if (last < text.length) parent.append(text.slice(last));
    };

    for (const raw of source.split("\n")) {
      const line = raw.trimEnd();
      const heading = line.match(/^(#{1,4})\s+(.*)$/);
      const bullet = line.match(/^\s*[-*]\s+(.*)$/);
      const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);

      if (bullet || numbered) {
        const tag = bullet ? "UL" : "OL";
        if (!list || list.tagName !== tag) {
          list = document.createElement(tag.toLowerCase());
          root.append(list);
        }
        const li = document.createElement("li");
        inline(li, (bullet || numbered)[1]);
        list.append(li);
        continue;
      }
      list = null;
      if (!line.trim()) continue;
      if (heading) {
        const h = document.createElement(heading[1].length <= 2 ? "h5" : "h6");
        inline(h, heading[2]);
        root.append(h);
      } else {
        const p = document.createElement("p");
        inline(p, line);
        root.append(p);
      }
    }
    return root;
  }

  // ─────────────────────────────── specimen ───────────────────────────────
  // A worked example on the landing section: sentences type themselves out and
  // colour as they go, so the idea is demonstrated rather than described.

  const SPECIMENS = [
    "मुझे कल morning एक meeting schedule करनी है",
    // The case worth showing: every English word transliterated into
    // Devanagari by the recogniser, and recovered anyway.
    "आई वांट जस्ट चेक थिस लेटेस्ट अपडेट",
    "please send the invoice before Friday",
    "बैठक कल सुबह दस बजे शुरू होगी",
  ];

  /** The first `n` characters of an analysed line, runs intact. */
  function prefixRuns(runs, n) {
    const out = [];
    let used = 0;
    for (const run of runs) {
      if (used >= n) break;
      const take = Math.min(run.text.length, n - used);
      out.push({ text: run.text.slice(0, take), kind: run.kind, english: run.english });
      used += take;
    }
    return out;
  }

  async function analyse(text) {
    const response = await fetch(`/api/analyse?text=${encodeURIComponent(text)}`);
    if (!response.ok) throw new Error("analyse failed");
    return response.json();
  }

  function runSpecimen() {
    if (!ui.specimen) return;

    let index = 0;

    const show = async () => {
      const text = SPECIMENS[index];
      let analysis;
      try {
        analysis = await analyse(text);
      } catch (error) {
        // The landing page should still read if the API is unreachable.
        ui.specimen.replaceChildren(paint(text));
        ui.specimenLabel.textContent = "";
        return;
      }

      const label = SCRIPT_NAMES[analysis.language] || analysis.language;

      if (window.Motion.reduced) {
        ui.specimen.replaceChildren(renderRuns(analysis.segments));
        ui.specimenLabel.textContent = label;
        return;
      }

      let shown = 0;
      ui.specimenLabel.textContent = "listening";

      const tick = () => {
        shown += 1;
        ui.specimen.replaceChildren(renderRuns(prefixRuns(analysis.segments, shown)));
        const caret = document.createElement("span");
        caret.className = "caret";
        ui.specimen.appendChild(caret);

        if (shown < text.length) {
          setTimeout(tick, 42);
          return;
        }
        ui.specimen.replaceChildren(renderRuns(analysis.segments));
        ui.specimenLabel.textContent = label;
        setTimeout(() => {
          index = (index + 1) % SPECIMENS.length;
          show();
        }, 2800);
      };

      tick();
    };

    // Only run while it is on screen; typing into a hidden element is waste.
    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting) {
        observer.disconnect();
        show();
      }
    });
    observer.observe(ui.specimen);
  }

  // ──────────────────────────────── wiring ────────────────────────────────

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

  // Hover springs on the step rows: a small nudge that reports the row is live
  // without a transition on every property.
  if (canHover) {
    for (const step of document.querySelectorAll(".step")) {
      hoverSpring(step, {
        from: 0,
        to: 6,
        tension: 300,
        friction: 22,
        apply: (x) => {
          step.style.transform = `translate3d(${x}px, 0, 0)`;
        },
      });
    }
  }

  // ───────────────────────────────── boot ─────────────────────────────────

  (async () => {
    meter.clear();
    history.refresh();
    notes.refresh();
    runSpecimen();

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

  // A console handle: useful for checking how a sentence paints without
  // needing a microphone.
  window.polyscribe = { live, history, notes, paint, recorder };
})();
