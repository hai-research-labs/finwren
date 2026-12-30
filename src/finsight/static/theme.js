// The visitor's choice of theme: system, light or dark. Loaded in the head of every page, before
// anything is drawn, so that a dark page never starts white. The choice stays in this browser;
// data-theme on <html> says which colours of site.css and which logo are used.
(() => {
  "use strict";
  const STORE = "finsight.theme";
  const root = document.documentElement;
  const system = matchMedia("(prefers-color-scheme: dark)");
  let choice = ""; // "" follows the system

  function read() {
    try { choice = localStorage.getItem(STORE) || ""; } catch (e) {} // storage can be blocked
    if (choice !== "light" && choice !== "dark") choice = "";
  }
  function show() {
    root.dataset.theme = choice || (system.matches ? "dark" : "light");
    const control = document.getElementById("theme");
    if (control) control.value = choice;
  }
  function refresh() { read(); show(); }

  refresh();
  system.addEventListener("change", show);
  addEventListener("storage", refresh);  // chosen in another tab
  addEventListener("pageshow", refresh); // also when the browser goes back to a kept page
  addEventListener("DOMContentLoaded", () => {
    show();
    document.getElementById("theme").addEventListener("change", (e) => {
      choice = e.target.value;
      try {
        if (choice) localStorage.setItem(STORE, choice);
        else localStorage.removeItem(STORE);
      } catch (e) {}
      show();
    });
  });
})();
