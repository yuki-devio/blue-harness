// Keep the monitor on the same snapshot while the user chooses a run.
const picker = document.querySelector(".run-picker");
const interval = Number(document.currentScript.dataset.refresh) * 1000;
let timer;

function scheduleRefresh() {
  clearTimeout(timer);
  if (interval && !picker?.open) {
    timer = setTimeout(() => {
      if (!picker?.open) window.location.reload();
    }, interval);
  }
}

if (picker) {
  const trigger = picker.querySelector("summary");
  const choices = Array.from(picker.querySelectorAll("li a"));
  picker.addEventListener("toggle", scheduleRefresh);
  picker.addEventListener("keydown", event => {
    if (event.key === "Escape" && picker.open) {
      picker.open = false;
      trigger.focus();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      picker.open = true;
      const index = choices.indexOf(document.activeElement);
      const next = event.key === "ArrowDown" ? Math.min(index + 1, choices.length - 1)
        : (index < 0 ? choices.length - 1 : Math.max(0, index - 1));
      choices[next].focus();
    }
  });
  document.addEventListener("click", event => {
    if (!picker.contains(event.target)) picker.open = false;
  });
}
scheduleRefresh();
