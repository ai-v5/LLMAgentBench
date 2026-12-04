(() => {
  "use strict";

  const table = document.querySelector(".summary-table");
  const headers = Array.from(table.tHead.rows[0].cells);
  const body = table.tBodies[0];
  const originalRows = Array.from(body.rows);
  const collator = new Intl.Collator("zh-CN", { numeric: true });

  for (const header of headers) {
    header.querySelector("button").addEventListener("click", () => {
      const descending = header.getAttribute("aria-sort") !== "descending";
      const column = header.cellIndex;
      const rows = originalRows.slice().sort((left, right) => {
        const a = left.cells[column].textContent.trim();
        const b = right.cells[column].textContent.trim();
        if (a === "—" || b === "—") return Number(a === "—") - Number(b === "—");
        const order = header.dataset.sortType === "text"
          ? collator.compare(a, b)
          : Number.parseFloat(a) - Number.parseFloat(b);
        return descending ? -order : order;
      });

      for (const th of headers) th.removeAttribute("aria-sort");
      header.setAttribute("aria-sort", descending ? "descending" : "ascending");
      body.append(...rows);
    });
  }
})();
