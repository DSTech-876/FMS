/* Filters a chart-of-account <select> as the user types into the search box
   linked to it with data-account-search="<select id>". Every search word must
   appear in the option's code or description. Without JS the full list works. */
(function () {
  function init(input) {
    var select = document.getElementById(input.getAttribute("data-account-search"));
    if (!select) return;
    var status = document.getElementById(input.getAttribute("aria-describedby"));
    var options = Array.prototype.slice.call(select.options).map(function (o) {
      return { el: o, text: o.text.toLowerCase() };
    });

    function filter() {
      var terms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      var shown = 0, first = null;
      options.forEach(function (o) {
        var match = terms.every(function (t) { return o.text.indexOf(t) !== -1; });
        o.el.hidden = !match;
        o.el.disabled = !match;
        if (match) { shown += 1; if (!first) first = o.el; }
      });
      if (select.selectedOptions.length && select.selectedOptions[0].hidden) select.value = "";
      if (shown === 1 && first) select.value = first.value;
      if (status) {
        status.textContent = terms.length
          ? shown + " of " + options.length + " accounts match" + (shown === 0 ? " — try fewer words." : ".")
          : options.length + " accounts. Type to narrow the list, then pick one.";
      }
    }

    input.addEventListener("input", filter);
    input.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") { e.preventDefault(); select.focus(); }
      if (e.key === "Enter") { e.preventDefault(); if (!select.value) { var o = select.querySelector("option:not([hidden])"); if (o) select.value = o.value; } select.focus(); }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-account-search]").forEach(init);
  });
})();
