// Egyptian date inputs: the visible field is dd/mm/yyyy, the hidden field is ISO.
// Original code. Keeps a deterministic format regardless of browser locale.
(function () {
  function toIso(raw) {
    var text = (raw || "").replace(/[٠-٩]/g, function (d) {
      return String.fromCharCode(d.charCodeAt(0) - 0x0660);
    }).trim();
    var parts = text.split(/[\/\-.]/);
    if (parts.length !== 3 || !parts.every(function (p) { return /^\d+$/.test(p); })) return "";
    var day = parseInt(parts[0], 10), month = parseInt(parts[1], 10), year = parseInt(parts[2], 10);
    if (year < 100) year += 2000;
    if (month < 1 || month > 12 || day < 1 || day > 31) return "";
    var probe = new Date(Date.UTC(year, month - 1, day));
    if (probe.getUTCFullYear() !== year || probe.getUTCMonth() !== month - 1 || probe.getUTCDate() !== day) return "";
    return year + "-" + String(month).padStart(2, "0") + "-" + String(day).padStart(2, "0");
  }

  function sync(input) {
    var target = document.getElementById(input.dataset.isoTarget);
    if (target) target.value = toIso(input.value);
    input.classList.toggle("invalid", toIso(input.value) === "" && input.value !== "");
  }

  document.querySelectorAll("input.date-eg").forEach(function (input) {
    sync(input);
    input.addEventListener("input", function () { sync(input); });
    input.addEventListener("blur", function () {
      var iso = toIso(input.value);
      if (iso) {
        var parts = iso.split("-");
        input.value = parts[2] + "/" + parts[1] + "/" + parts[0];
      }
      sync(input);
    });
  });
})();
