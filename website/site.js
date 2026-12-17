// Halo's website: links, the song light that follows each track, the handset, and the pickers.
// Everything here is an enhancement: without it the page still reads, links and downloads.
(() => {
  "use strict";

  const site = window.HALO_SITE || {};
  const repo = (site.repositoryUrl || "").replace(/\/+$/, "");
  if (repo) {
    document.querySelectorAll("[data-repository]").forEach((a) => { a.href = repo; });
    document.querySelectorAll("[data-releases]").forEach((a) => { a.href = repo + "/releases"; });
    document.querySelectorAll("[data-checksums]").forEach((a) => { a.href = repo + "/releases/latest/download/SHA256SUMS.txt"; });
  }
  if (site.downloadUrl) {
    document.querySelectorAll("[data-download]").forEach((a) => { a.href = site.downloadUrl; });
  }

  const body = document.body;
  const root = document.documentElement;
  const tracks = [...document.querySelectorAll("main > .track[data-track]")];
  const chips = [...document.querySelectorAll(".tracks a[data-go]")];
  const prev = document.querySelector('.key[data-step="prev"]');
  const next = document.querySelector('.key[data-step="next"]');
  const play = document.querySelector(".key-play");
  const timeline = document.querySelector(".timeline");
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

  // ---- the song light: each track tints the light around the screen ----
  let current = 0;
  const light = { a: null, b: null };
  function setLight(a, b) {
    if (!a || !b || (a === light.a && b === light.b)) return;
    light.a = a; light.b = b;
    root.style.setProperty("--song-a", a);
    root.style.setProperty("--song-b", b);
  }
  function colours(index) {
    const track = tracks[index];
    if (index === 0 && heroPrint) return [heroPrint.dataset.a, heroPrint.dataset.b];
    return [track.dataset.a, track.dataset.b];
  }
  function show(index) {
    if (index < 0 || index >= tracks.length) return;
    current = index;
    body.dataset.track = String(index + 1);
    setLight(...colours(index));
    chips.forEach((chip, i) => {
      if (i === index) chip.setAttribute("aria-current", "true");
      else chip.removeAttribute("aria-current");
      chip.parentElement.classList.toggle("is-current", i === index);
    });
    if (prev) {
      prev.href = "#" + tracks[Math.max(0, index - 1)].id;
      if (index === 0) prev.setAttribute("aria-disabled", "true"); else prev.removeAttribute("aria-disabled");
    }
    if (next) {
      next.href = "#" + tracks[Math.min(tracks.length - 1, index + 1)].id;
      if (index === tracks.length - 1) next.setAttribute("aria-disabled", "true"); else next.removeAttribute("aria-disabled");
    }
  }

  // ---- after hours: the gallery's lights go down as track 03 rises, and come back as it leaves ----
  const roomsTrack = document.getElementById("rooms");
  const themeColour = document.querySelector('meta[name="theme-color"]');
  const clamp = (value) => Math.max(0, Math.min(1, value));
  // The level is set on the two night layers only, so scrolling never has to restyle the whole page.
  const nightLayers = [...document.querySelectorAll(".night, .page-halo")];
  let nightOn = false;
  let dimOn = false;
  let nightLevel = "";
  function lights(box) {
    if (!box) return;
    const view = window.innerHeight;
    // Dark from when the track's top passes 75% of the window to when it reaches 25%, and back the same way.
    const arriving = clamp((view * 0.75 - box.top) / (view * 0.5));
    const leaving = clamp((box.bottom - view * 0.25) / (view * 0.5));
    const level = Math.min(arriving, leaving);
    const value = level.toFixed(3);
    if (value !== nightLevel) {
      nightLevel = value;
      nightLayers.forEach((layer) => { layer.style.opacity = value; });
    }
    // The lettering turns over halfway, when both inks read equally on the half-lit wall.
    if ((level > 0.5) !== nightOn) {
      nightOn = level > 0.5;
      root.classList.toggle("is-night", nightOn);
      if (themeColour) themeColour.content = nightOn ? "#141b18" : "#e7ece6";
    }
    if ((level > 0.005) !== dimOn) {
      dimOn = level > 0.005;
      root.classList.toggle("is-dim", dimOn);
    }
  }

  // The track whose body crosses the line 40% down the window is the one playing.
  // Everything is measured first and written after, so a scroll frame never forces a second layout.
  function pick() {
    const line = window.innerHeight * 0.4;
    let found = 0;
    tracks.forEach((track, i) => {
      if (track.getBoundingClientRect().top <= line) found = i;
    });
    const roomsBox = roomsTrack ? roomsTrack.getBoundingClientRect() : null;
    const underWay = window.scrollY > Math.min(160, window.innerHeight * 0.18);
    const max = root.scrollHeight - window.innerHeight;
    const progress = max > 0 ? Math.min(1, window.scrollY / max).toFixed(4) : "0";
    if (found !== current) show(found);
    // The first view belongs to the headline and the lit screen; the handset rises once the visitor moves on.
    if (underWay !== body.classList.contains("is-under-way")) body.classList.toggle("is-under-way", underWay);
    lights(roomsBox);
    if (timeline) timeline.style.setProperty("--progress", progress);
  }
  let queued = false;
  function onScroll() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; pick(); });
  }

  // ---- track 01: three prints change the song on the monitor ----
  const prints = [...document.querySelectorAll(".print")];
  const shots = [...document.querySelectorAll(".screen-shot")];
  const shotAlts = [
    "Halo's Listening page with the Afterglow cover, captured from the app",
    "Halo's Listening page with the Paper moons cover, captured from the app",
    "Halo's Listening page with the Low tide cover, captured from the app",
  ];
  let heroPrint = prints[0] || null;
  function choosePrint(index) {
    const print = prints[index];
    if (!print) return;
    heroPrint = print;
    prints.forEach((p, i) => {
      p.classList.toggle("is-on", i === index);
      p.setAttribute("aria-pressed", String(i === index));
    });
    shots.forEach((shot, i) => {
      shot.classList.toggle("is-on", i === index);
      shot.alt = i === index ? shotAlts[i] : "";
    });
    if (current === 0) setLight(print.dataset.a, print.dataset.b);
  }
  let autoplay = null;
  let userChose = false;
  prints.forEach((print, i) => {
    print.addEventListener("click", () => {
      userChose = true;
      stopAutoplay();
      choosePrint(i);
    });
  });

  // While the first track is on screen, the song changes on its own every few seconds,
  // until a visitor picks a print, presses the pause key, or prefers less motion.
  function startAutoplay() {
    if (autoplay || userChose || still() || prints.length < 2) return;
    autoplay = window.setInterval(() => {
      if (current !== 0 || document.hidden) return;
      const at = prints.indexOf(heroPrint);
      choosePrint((at + 1) % prints.length);
    }, 6500);
  }
  function stopAutoplay() {
    if (autoplay) window.clearInterval(autoplay);
    autoplay = null;
  }

  // ---- the play key pauses the page's motion ----
  let paused = false;
  function still() { return paused || reduce.matches; }
  function applyStill() {
    body.classList.toggle("is-still", still());
    if (play) {
      play.setAttribute("aria-pressed", String(still()));
      play.setAttribute("aria-label", still() ? "Play the page's motion" : "Pause the page's motion");
    }
    if (still()) stopAutoplay(); else startAutoplay();
  }
  if (play) {
    play.hidden = false;
    play.addEventListener("click", () => {
      if (reduce.matches) return;
      paused = !paused;
      applyStill();
    });
  }
  if (reduce.addEventListener) reduce.addEventListener("change", applyStill);

  // ---- framed captures lean toward the pointer ----
  const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  document.querySelectorAll("[data-tilt]").forEach((frame) => {
    let frameRequest = 0;
    frame.addEventListener("pointermove", (event) => {
      if (!finePointer.matches || still()) return;
      const box = frame.getBoundingClientRect();
      const x = clamp((event.clientX - box.left) / box.width);
      const y = clamp((event.clientY - box.top) / box.height);
      cancelAnimationFrame(frameRequest);
      frameRequest = requestAnimationFrame(() => {
        frame.style.setProperty("--ry", ((x - 0.5) * 5).toFixed(2) + "deg");
        frame.style.setProperty("--rx", ((0.5 - y) * 3.5).toFixed(2) + "deg");
        frame.style.setProperty("--gx", (x * 100).toFixed(1) + "%");
        frame.style.setProperty("--gy", (y * 100).toFixed(1) + "%");
        frame.classList.add("is-tilting");
      });
    });
    frame.addEventListener("pointerleave", () => {
      cancelAnimationFrame(frameRequest);
      frame.classList.remove("is-tilting");
      ["--rx", "--ry"].forEach((name) => frame.style.removeProperty(name));
    });
  });

  // ---- track 02: the heading is sung word by word when it comes into view ----
  const sung = document.querySelector(".sung");
  if (sung && !still() && "IntersectionObserver" in window) {
    const words = sung.textContent.trim().split(/\s+/);
    sung.textContent = "";
    words.forEach((word, i) => {
      const span = document.createElement("span");
      span.className = "w";
      span.style.setProperty("--i", String(i));
      span.textContent = word;
      sung.append(span);
      if (i < words.length - 1) sung.append(" ");
    });
    sung.classList.add("is-waiting");
    const listen = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      sung.classList.remove("is-waiting");
      sung.classList.add("is-sung");
      listen.disconnect();
    }, { threshold: 1, rootMargin: "0px 0px -18% 0px" });
    listen.observe(sung);
  }

  // ---- framed work swings into place the first time it comes into view ----
  // Where the browser can tie animation to the scroll, site.css moves these pieces in 3D instead.
  const scrollDriven = !!(window.CSS && CSS.supports && CSS.supports("animation-timeline: view()"));
  const hangs = [...document.querySelectorAll(".hang")];
  if (hangs.length && !still() && !scrollDriven && "IntersectionObserver" in window) {
    const hang = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.remove("is-waiting");
        hang.unobserve(entry.target);
      });
    }, { threshold: 0.08, rootMargin: "0px 0px -8% 0px" });
    hangs.forEach((item) => {
      if (item.parentElement && item.parentElement.classList.contains("shelf")) {
        item.style.setProperty("--d", String([...item.parentElement.children].indexOf(item)));
      }
      if (item.getBoundingClientRect().top < window.innerHeight) return;  // already in view: leave it be
      item.classList.add("is-waiting");
      hang.observe(item);
    });
  }

  // ---- track 03: the room picker ----
  let roomImg = document.getElementById("room-img");
  let roomSpill = document.getElementById("room-spill");
  const roomName = document.getElementById("room-name");
  const roomText = document.getElementById("room-text");
  const roomKeys = [...document.querySelectorAll(".room-key")];
  const roomAlts = {
    "flow-lyrics": "The Flow lyrics room: a river of magenta and teal light with the lyric 'you' large in the middle",
    flow: "The Flow room: the Low tide cover on the left of a magenta and teal river of light, lyrics on the right",
    vinyl: "The Vinyl room: a turntable with the cover turning on the record's label, lyrics on the right",
    horizon: "The Horizon room: a teal sun setting over still water under a dark magenta sky, a lyric line above",
    lyrics: "The Lyrics only room: lyric lines on a dark green wall, the sung word lit",
    studio: "The Listening room: the cover on the left, lyrics on the right, in a quiet dark room",
    cinema: "The Cinema room: a wide beam of light with the lyrics at its centre",
    orbit: "The Orbit room: the cover held inside thin luminous rings, lyrics on the right",
  };
  const loaded = new Set(["flow-lyrics"]);
  function preload(key) {
    if (loaded.has(key)) return;
    loaded.add(key);
    const img = new Image();
    img.src = "assets/rooms/" + key + ".webp";
  }
  // A new room is decoded first, then laid over the old one and faded in, so the picture never dips
  // to black between rooms. The old layer is removed once it is fully covered.
  function layerFor(current, src, alt) {
    const layer = current.cloneNode(false);
    layer.removeAttribute("id");
    layer.removeAttribute("loading");
    layer.classList.remove("is-on");
    layer.src = src;
    layer.alt = alt;
    return layer;
  }
  function reveal(outgoing, incoming) {
    incoming.id = outgoing.id;
    outgoing.removeAttribute("id");
    outgoing.alt = "";
    outgoing.after(incoming);
    getComputedStyle(incoming).opacity;  // start from hidden, so the fade runs
    incoming.classList.add("is-on");
    window.setTimeout(() => {
      let older = incoming.previousElementSibling;
      while (older && older.tagName === "IMG" && older.classList.contains("spill") === incoming.classList.contains("spill")) {
        const before = older.previousElementSibling;
        older.remove();
        older = before;
      }
    }, reduce.matches ? 0 : 700);
  }
  let roomTurn = 0;
  function chooseRoom(key) {
    const button = roomKeys.find((b) => b.dataset.room === key);
    if (!button || !roomImg) return;
    roomKeys.forEach((b) => {
      b.classList.toggle("is-on", b === button);
      b.setAttribute("aria-pressed", String(b === button));
    });
    roomName.textContent = button.dataset.name;
    roomText.textContent = button.dataset.text;
    turnRing(key);
    const turn = ++roomTurn;
    const src = "assets/rooms/" + key + ".webp";
    if (roomImg.getAttribute("src") === src) return;
    const picture = layerFor(roomImg, src, roomAlts[key] || button.dataset.name);
    const spill = roomSpill ? layerFor(roomSpill, src, "") : null;
    const decoded = [picture, spill].filter(Boolean).map((img) => (img.decode ? img.decode().catch(() => {}) : Promise.resolve()));
    Promise.all(decoded).then(() => {
      if (turn !== roomTurn) return;
      reveal(roomImg, picture);
      roomImg = picture;
      if (spill) { reveal(roomSpill, spill); roomSpill = spill; }
    });
  }
  roomKeys.forEach((button) => {
    button.addEventListener("click", () => chooseRoom(button.dataset.room));
    button.addEventListener("pointerenter", () => preload(button.dataset.room));
    button.addEventListener("focus", () => preload(button.dataset.room));
  });
  const roomList = document.querySelector(".room-list");
  if (roomList) {
    roomList.addEventListener("keydown", (event) => {
      const keys = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };
      if (!(event.key in keys)) return;
      const at = roomKeys.indexOf(document.activeElement);
      if (at < 0) return;
      event.preventDefault();
      const to = roomKeys[(at + keys[event.key] + roomKeys.length) % roomKeys.length];
      to.focus();
      chooseRoom(to.dataset.room);
    });
  }
  // Fetch the other rooms once the after-hours track is near.
  const rooms = document.getElementById("rooms");
  if (rooms && "IntersectionObserver" in window) {
    const near = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        roomKeys.forEach((b) => preload(b.dataset.room));
        near.disconnect();
      }
    }, { rootMargin: "600px 0px" });
    near.observe(rooms);
  }


  // ---- the ring: on wide screens the eight rooms stand round in 3D, and the chosen one turns to face you ----
  const roomView = document.querySelector(".room-view");
  const ringQuery = window.matchMedia("(min-width: 961px) and (prefers-reduced-motion: no-preference)");
  let ring = null;
  let ringIndex = 0;
  let ringAngle = 0;
  function currentRoom() {
    const on = roomKeys.find((b) => b.classList.contains("is-on"));
    return on ? on.dataset.room : roomKeys.length ? roomKeys[0].dataset.room : "";
  }
  function turnRing(key) {
    if (!ring) return;
    const n = roomKeys.length;
    const target = roomKeys.findIndex((b) => b.dataset.room === key);
    if (target < 0) return;
    const delta = ((((target - ringIndex) % n) + n + Math.floor(n / 2)) % n) - Math.floor(n / 2);  // the short way round
    ringIndex = target;
    ringAngle -= delta * (360 / n);
    ring.style.setProperty("--ring-turn", ringAngle + "deg");
    [...ring.children].forEach((panel, i) => {
      const away = Math.min((i - target + n) % n, (target - i + n) % n);
      panel.classList.toggle("is-front", away === 0);
      panel.classList.toggle("is-near", away === 1);
    });
  }
  function buildRing() {
    if (ring || !roomView || !ringQuery.matches || roomKeys.length < 3) return;
    const stage = document.createElement("div");
    stage.className = "room-stage";
    stage.setAttribute("aria-hidden", "true");  // the room list above is the control; the ring is the picture
    stage.style.setProperty("--n", String(roomKeys.length));
    ring = document.createElement("div");
    ring.className = "room-ring";
    roomKeys.forEach((button, i) => {
      const panel = document.createElement("div");
      panel.className = "room-panel";
      panel.style.setProperty("--i", String(i));
      const img = document.createElement("img");
      img.src = "assets/rooms/" + button.dataset.room + ".webp";
      img.width = 1600;
      img.height = 900;
      img.alt = "";
      img.decoding = "async";
      img.loading = "lazy";
      panel.append(img);
      panel.addEventListener("click", () => chooseRoom(button.dataset.room));
      ring.append(panel);
    });
    stage.append(ring);
    roomView.querySelector(".room-frame").before(stage);
    roomView.classList.add("has-ring");
    ringIndex = 0;
    ringAngle = 0;
    ring.style.transition = "none";      // face the chosen room straight away, then turn smoothly from here on
    turnRing(currentRoom());
    getComputedStyle(ring).transform;
    ring.style.transition = "";
  }
  function dropRing() {
    if (!ring) return;
    ring.parentElement.remove();
    ring = null;
    roomView.classList.remove("has-ring");
  }
  buildRing();
  const onRingQuery = () => (ringQuery.matches ? buildRing() : dropRing());
  if (ringQuery.addEventListener) ringQuery.addEventListener("change", onRingQuery);

  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll);
  show(0);
  pick();
  applyStill();
})();
