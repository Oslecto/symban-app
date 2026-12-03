// The notification sound (K232): two short tones, 660 Hz then 880 Hz, 90 ms
// each with a soft envelope and a peak gain of 0.12 (about 220 ms in all),
// made with Web Audio so there is no file to ship. Browsers keep audio
// silent until the person interacts with the page, so unlock() runs on a
// click or a key press; play() then sounds once. Where the browser has no
// Web Audio or refuses it, nothing plays and nothing throws: the sound is a
// nicety.
(function (root) {
  "use strict";

  const PEAK = 0.12;
  const LENGTH = 0.09;
  const GAP = 0.13;
  const TONES = [660, 880];
  let context = null;

  function audio() {
    if (context) return context;
    const Context = root.AudioContext || root.webkitAudioContext;
    if (!Context) return null;
    context = new Context();
    return context;
  }

  // Resolves to whether audio may play now. A refused resume() (no
  // gesture yet) is the silent case above, so its error is the answer.
  function unlock() {
    const ctx = audio();
    if (!ctx) return Promise.resolve(false);
    if (ctx.state === "running") return Promise.resolve(true);
    return ctx.resume().then(
      () => ctx.state === "running",
      () => false,
    );
  }

  function tone(ctx, frequency, start) {
    const oscillator = ctx.createOscillator();
    const gain = ctx.createGain();
    oscillator.type = "sine";
    oscillator.frequency.value = frequency;
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.linearRampToValueAtTime(PEAK, start + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + LENGTH);
    oscillator.connect(gain);
    gain.connect(ctx.destination);
    oscillator.start(start);
    oscillator.stop(start + LENGTH);
  }

  // Whether play() can sound now, without waiting: audio was unlocked by a
  // touch on this page and is running (K238.2).
  function ready() {
    return context !== null && context.state === "running";
  }

  // Resolves to whether the sound played.
  function play() {
    return unlock().then((running) => {
      if (!running) return false;
      const start = context.currentTime + 0.01;
      TONES.forEach((frequency, index) => tone(context, frequency, start + index * GAP));
      return true;
    });
  }

  root.SymbanChime = { unlock, ready, play };
})(window);
