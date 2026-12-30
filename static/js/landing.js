"use strict";
(() => {
  const node = (i) => document.querySelector(`[data-n="${i}"]`);
  const edge = (i) => document.querySelector(`[data-e="${i}"]`);
  const hold = document.getElementById("hold");
  let timers = [], urgent = true;
  function play() {
    timers.forEach(clearTimeout);
    document.querySelectorAll(".demo .on,.demo .hold").forEach((e) => e.classList.remove("on", "hold"));
    hold.textContent = "Needs approval";
    const at = (ms, fn) => timers.push(setTimeout(fn, ms));
    const on = (el) => el.classList.add("on");
    at(100, () => on(node(0)));
    at(600, () => on(edge(0)));
    at(1200, () => on(node(1)));
    if (urgent) {
      at(2100, () => on(edge(1)));
      at(2800, () => node(2).classList.add("hold"));
      at(4200, () => { hold.textContent = "Approved"; on(node(2)); });
    } else {
      at(2100, () => on(edge(2)));
      at(2800, () => on(node(3)));
    }
    urgent = !urgent;
  }
  document.getElementById("play").addEventListener("click", play);
  play();
})();
