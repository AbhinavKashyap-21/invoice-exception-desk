"use strict";
// Runs before the page is drawn, so the wrong theme never flashes. Dark unless the reader chose light.
try { if (localStorage.getItem("theme") === "light") document.documentElement.dataset.theme = "light"; } catch { /* storage is off: stay dark */ }
