const steps = [...document.querySelectorAll(".steps a")];
const panels = [...document.querySelectorAll(".tour article")];

function showStep() {
  const match = panels.find((panel) => "#" + panel.id === location.hash);
  const current = match ?? panels[0];
  panels.forEach((panel) => { panel.hidden = panel !== current; });
  steps.forEach((step) => {
    if (step.hash === "#" + current.id) {
      step.setAttribute("aria-current", "step");
    } else {
      step.removeAttribute("aria-current");
    }
  });
  document.querySelector("#current-step").textContent =
    current.querySelector("h3").textContent;
}

document.querySelector(".steps").addEventListener("click", (event) => {
  const step = event.target.closest("a");
  if (!step || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  history.pushState(null, "", step.hash);
  showStep();
});
window.addEventListener("hashchange", showStep);
showStep();
