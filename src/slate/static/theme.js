// Runs before the page draws, so the chosen theme doesn't flash. "system" follows the
// computer: slate when it is dark, chalk when it is light.
(() => {
  const dark = matchMedia("(prefers-color-scheme: dark)");
  const older = { auto: "system", light: "chalk", dark: "slate" };
  const read = () => {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem("slate.theme")); } catch { /* no storage */ }
    return older[saved] ?? saved ?? "slate";
  };
  const apply = (name) => {
    document.documentElement.dataset.theme = name === "system" ? (dark.matches ? "slate" : "chalk") : name;
  };
  dark.addEventListener("change", () => apply(read()));
  window.slateTheme = { read, apply };
  apply(read());
})();
