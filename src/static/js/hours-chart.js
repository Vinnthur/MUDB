"use strict";
(() => {
  const data = JSON.parse(document.getElementById("hours_data").textContent);
  const colors = { Movies: "#f97316", TV: "#10b981", Anime: "#3b82f6" };
  const options = (stacked) => ({
    maintainAspectRatio: false,
    plugins: { datalabels: { display: false }, legend: { display: stacked } },
    scales: { x: { stacked }, y: { stacked, beginAtZero: true } },
  });
  new Chart(document.getElementById("hoursTotal"), {
    type: "bar",
    data: {
      labels: data.categories,
      datasets: [{ data: data.totals, backgroundColor: data.categories.map((c) => colors[c]) }],
    },
    options: options(false),
  });
  new Chart(document.getElementById("hoursMonthly"), {
    type: "bar",
    data: {
      labels: data.months,
      datasets: data.categories.map((name, index) => ({
        label: name,
        data: data.monthly[index],
        backgroundColor: colors[name],
      })),
    },
    options: options(true),
  });
})();
