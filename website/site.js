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

  // The track whose body crosses the line 40% down the window is the one playing.
  function pick() {
    const line = window.innerHeight * 0.4;
    let found = 0;
    tracks.forEach((track, i) => {
      if (track.getBoundingClientRect().top <= line) found = i;
    });
    if (found !== current) show(found);
    if (timeline) {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      timeline.style.setProperty("--progress", max > 0 ? Math.min(1, window.scrollY / max).toFixed(4) : "0");
    }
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

  // ---- track 03: the room picker ----
  const roomImg = document.getElementById("room-img");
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
  let swapTimer = 0;
  function chooseRoom(key) {
    const button = roomKeys.find((b) => b.dataset.room === key);
    if (!button || !roomImg) return;
    roomKeys.forEach((b) => {
      b.classList.toggle("is-on", b === button);
      b.setAttribute("aria-pressed", String(b === button));
    });
    roomName.textContent = button.dataset.name;
    roomText.textContent = button.dataset.text;
    const src = "assets/rooms/" + key + ".webp";
    if (roomImg.getAttribute("src") === src) return;
    window.clearTimeout(swapTimer);
    const swap = () => {
      roomImg.src = src;
      roomImg.alt = roomAlts[key] || button.dataset.name;
      roomImg.classList.remove("is-swapping");
    };
    if (reduce.matches) { swap(); return; }
    roomImg.classList.add("is-swapping");
    swapTimer = window.setTimeout(swap, 180);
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

  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll);
  show(0);
  pick();
  applyStill();
})();
