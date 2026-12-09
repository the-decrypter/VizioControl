"use strict";

const query = new URLSearchParams(location.search);
const get = id => document.getElementById(id);
const panel = get("panel");
const exit = get("exit");
const play = get("play");
const timers = [];
let audio;
let oscillator;
let stopped = false;
let blackPlayback = false;

function later(callback, milliseconds) {
  timers.push(setTimeout(() => { if (!stopped) callback(); }, milliseconds));
}

function stop() {
  if (stopped) return;
  stopped = true;
  blackPlayback = false;
  timers.forEach(clearTimeout);
  if (oscillator) oscillator.stop();
  if (audio) audio.close().catch(() => {});
  get("terminal").hidden = get("track").hidden = play.hidden = true;
  panel.hidden = false;
  get("modeLabel").textContent = "VizioControl";
  get("title").textContent = "Effect ended";
  get("detail").textContent = "Press Home on your remote to return to the TV.";
  exit.hidden = true;
}

exit.addEventListener("click", stop);
document.addEventListener("click", event => {
  if (blackPlayback && event.target !== play) stop();
});
window.addEventListener("keydown", event => {
  if (["Escape", "Backspace", "BrowserBack", "GoBack"].includes(event.key) ||
      (blackPlayback && ["Enter", " ", "Select"].includes(event.key))) {
    event.preventDefault();
    stop();
  }
  if (event.key === "ArrowLeft" && !play.hidden) play.focus();
  if (event.key === "ArrowRight" && !exit.hidden) exit.focus();
});
window.addEventListener("pagehide", stop);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stop();
});

function scare() {
  get("modeLabel").textContent = "VizioControl simulation";
  exit.focus();
  later(() => {
    panel.hidden = false;
    get("title").textContent = "TV is updating";
    get("detail").textContent = "Simulated update in progress";
    get("track").hidden = false;
    for (let step = 1; step <= 20; step++) {
      later(() => {
        get("bar").style.width = step * 5 + "%";
        get("track").setAttribute("aria-valuenow", String(step * 5));
      }, step * 250);
    }
  }, 5000);
  later(() => {
    get("title").textContent = "Update is working";
    get("detail").textContent = "Simulated update complete";
  }, 10500);
  later(() => {
    get("track").hidden = true;
    get("terminal").hidden = false;
    get("terminal").textContent = Array.from({length: 22}, (_, index) =>
      ["[VX] loading theatrical overlay", "01001011  01010011  00110001", "[OK] simulation task complete"][index % 3]
      + "     // " + (index + 1)).join("\n");
    get("title").textContent = "Your TV has been hacked by VizioControl";
    get("detail").textContent = "Scare Mode · This was a simulation.";
  }, 13000);
  later(stop, 25000);
}

function noisyMachine() {
  const clamp = (input, min, max, fallback) => {
    const value = Number(input);
    return input !== null && Number.isFinite(value) ? Math.max(min, Math.min(max, value)) : fallback;
  };
  const hz = Math.round(clamp(query.get("hz"), 80, 2000, 440));
  const volume = Math.round(clamp(query.get("volume"), 0, 25, 8));
  const continuous = query.get("duration") === "continuous";
  panel.hidden = play.hidden = false;
  get("modeLabel").textContent = "VizioControl audio";
  get("title").textContent = "Noisy Machine";
  get("detail").textContent = hz + " Hz · " + volume + "%"
    + (continuous ? " · Continuous" : " · 20 seconds")
    + " · Press OK or Back to stop after the screen goes black";
  play.focus();
  play.addEventListener("click", async () => {
    if (stopped || audio) return;
    try {
      const Context = window.AudioContext || window.webkitAudioContext;
      audio = new Context();
      await audio.resume();
      if (stopped) return;
      oscillator = audio.createOscillator();
      oscillator.frequency.value = hz;
      const gain = audio.createGain();
      gain.gain.value = 0;
      oscillator.connect(gain);
      gain.connect(audio.destination);
      gain.gain.linearRampToValueAtTime(volume / 250, audio.currentTime + 0.12);
      if (!continuous) {
        gain.gain.setValueAtTime(volume / 250, audio.currentTime + 19.8);
        gain.gain.linearRampToValueAtTime(0, audio.currentTime + 20);
      }
      oscillator.start();
      blackPlayback = true;
      play.hidden = panel.hidden = exit.hidden = true;
      document.body.focus();
      if (!continuous) later(stop, 20000);
    } catch {
      if (audio) audio.close().catch(() => {});
      audio = null;
      get("detail").textContent = "This TV browser could not start audio.";
    }
  });
  later(() => { if (!blackPlayback) stop(); }, 45000);
}

if (query.get("mode") === "scare") scare();
else if (query.get("mode") === "tone") noisyMachine();
else stop();
