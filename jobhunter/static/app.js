// Light / dark mode switch. Remembers your choice in this browser.
(function () {
  var root = document.documentElement;
  var saved = localStorage.getItem("theme");
  if (saved === "light" || saved === "dark") root.dataset.theme = saved;

  document.addEventListener("DOMContentLoaded", function () {
    var button = document.getElementById("theme-toggle");
    if (!button) return;
    button.addEventListener("click", function () {
      var dark = root.dataset.theme
        ? root.dataset.theme === "dark"
        : window.matchMedia("(prefers-color-scheme: dark)").matches;
      root.dataset.theme = dark ? "light" : "dark";
      localStorage.setItem("theme", root.dataset.theme);
    });
  });
})();

// Skipping a job: picking "Other" shows a box to write the reason in.
document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("select[data-other]").forEach(function (select) {
    var box = document.getElementById(select.dataset.other);
    if (!box) return;
    function update() {
      var other = select.value === "Other";
      box.hidden = !other;
      box.required = other;
    }
    select.addEventListener("change", function () {
      update();
      if (!box.hidden) box.focus();
    });
    update(); // the browser may keep "Other" picked after going back to the page
  });
});
