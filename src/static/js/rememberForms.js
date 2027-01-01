"use strict";
// Keep the import page's choices on the server. Keys and files are never kept.
(() => {
  const page = document.getElementById("remember-forms");
  const saved = JSON.parse(document.getElementById("form_memory").textContent);
  const skip = ["hidden", "password", "file", "submit", "button"];
  const fields = () =>
    [...page.querySelectorAll("input, select")].filter((f) => !skip.includes(f.type));
  const keyOf = (f) => {
    const name = f.name || f.getAttribute("x-model");
    if (!name) return null;
    const action = f.closest("form")?.getAttribute("action") || "";
    return `${action}|${name}${f.type === "radio" ? `|${f.value}` : ""}`;
  };
  const restore = () => {
    for (const field of fields()) {
      const key = keyOf(field);
      if (!(key in saved)) continue;
      if (field.type === "checkbox" || field.type === "radio") field.checked = saved[key];
      else field.value = saved[key];
      field.dispatchEvent(new Event("input", { bubbles: true }));
      field.dispatchEvent(new Event("change", { bubbles: true }));
    }
    let timer;
    const remember = (event) => {
      const field = event.target;
      const key = skip.includes(field.type) ? null : keyOf(field);
      if (!key) return;
      if (field.type === "radio") {
        for (const other of fields()) {
          if (other.type === "radio" && other.name === field.name && other.form === field.form)
            saved[keyOf(other)] = other.checked;
        }
      } else saved[key] = field.type === "checkbox" ? field.checked : field.value;
      clearTimeout(timer);
      timer = setTimeout(send, 300);
    };
    const send = () =>
      fetch(page.dataset.url, {
        method: "POST",
        keepalive: true,
        headers: { "X-CSRFToken": page.dataset.token, "Content-Type": "application/json" },
        body: JSON.stringify(saved),
      });
    page.addEventListener("input", remember);
    page.addEventListener("change", remember);
  };
  // Wait until Alpine has bound the controls
  window.addEventListener("load", () => setTimeout(restore, 0));
})();
