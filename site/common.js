/* Shared theme + navigation helper for Brownout static site */
(function () {
  const KEY = "brownout_site_theme";
  const pref = localStorage.getItem(KEY) || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", pref);

  window.toggleTheme = function () {
    const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
    const nxt = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", nxt);
    localStorage.setItem(KEY, nxt);
    document.querySelectorAll(".theme-btn").forEach(b => b.textContent = nxt === "dark" ? "☀ Light" : "☾ Dark");
  };

  window.addEventListener("DOMContentLoaded", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    document.querySelectorAll(".theme-btn").forEach(b => b.textContent = cur === "dark" ? "☀ Light" : "☾ Dark");
  });
})();
