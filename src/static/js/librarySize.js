"use strict";
// Item size, remembered per browser
(() => {
  const apply = (size) => document.documentElement.style.setProperty("--card", `${size}px`);
  let size = "180";
  try {
    size = localStorage.getItem("card-size") || size;
  } catch {}
  apply(size);
  const fill = () =>
    document.querySelectorAll("select[data-card-size]").forEach((select) => (select.value = size));
  document.addEventListener("DOMContentLoaded", fill);
  document.addEventListener("htmx:afterSwap", fill);
  document.addEventListener("change", (event) => {
    if (!event.target.matches("select[data-card-size]")) return;
    size = event.target.value;
    apply(size);
    try {
      localStorage.setItem("card-size", size);
    } catch {}
  });
})();

// Search, filter, sort and layout for collections and franchises
(() => {
  const update = () => {
    const bar = document.getElementById("group-toolbar");
    if (!bar) return;
    const value = (name) => bar.querySelector(`[name=${name}]`).value;
    const query = value("search").toLowerCase();
    const status = value("status");
    const sort = value("sort");
    document.querySelectorAll("[data-group]").forEach((group) => {
      const list = group.querySelector("ul");
      const cards = [...list.children];
      cards.forEach((card, index) => {
        card.dataset.order ??= index;
        const text = `${group.dataset.group} ${card.dataset.title}`.toLowerCase();
        card.hidden = !text.includes(query) || (status && card.dataset.status !== status);
      });
      cards.sort((a, b) => {
        if (sort === "title") return a.dataset.title.localeCompare(b.dataset.title);
        if (sort === "score") return (b.dataset.score || -1) - (a.dataset.score || -1);
        if (sort) return (a.dataset[sort] || "9999").localeCompare(b.dataset[sort] || "9999");
        return a.dataset.order - b.dataset.order;
      });
      list.append(...cards);
      list.classList.toggle("as-table", value("layout") === "table");
      group.hidden = cards.every((card) => card.hidden);
    });
  };
  document.addEventListener("input", (event) => {
    if (event.target.closest("#group-toolbar")) update();
  });
})();
