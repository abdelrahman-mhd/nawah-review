// Print button without inline handlers, so the CSP needs no script exceptions.
document.addEventListener("click", function (event) {
  if (event.target && event.target.id === "print-btn") {
    window.print();
  }
});
