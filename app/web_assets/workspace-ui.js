const byId = (id) => document.getElementById(id);

const number = new Intl.NumberFormat("fr-TN", {minimumFractionDigits: 3, maximumFractionDigits: 3});
const money = (value) => value == null || value === "" ? "—" : number.format(Number(value)) + " TND";
const dateLabel = (value) => value ? new Date(value).toLocaleString("fr-TN", {dateStyle: "short", timeStyle: "short", timeZone: "Africa/Tunis"}) : "—";

function element(tag, value, className) {
  const item = document.createElement(tag);
  if (value != null) item.textContent = value;
  if (className) item.className = className;
  return item;
}

function control(label, action, className = "quiet") {
  const button = element("button", label, className);
  button.type = "button";
  button.addEventListener("click", run(action));
  return button;
}

function table(headers, rows) {
  const frame = element("div", null, "table-scroll");
  if (headers.length >= 5) {
    frame.tabIndex = 0;
    frame.setAttribute("role", "region");
    frame.setAttribute("aria-label", "Tableau · " + headers.slice(0, 3).join(", "));
  }
  const grid = element("table");
  const header = grid.createTHead().insertRow();
  for (const title of headers) {
    const th = element("th", title);
    th.scope = "col";
    header.append(th);
  }
  const body = grid.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) {
      const cell = line.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? "—";
    }
  }
  frame.append(grid);
  return frame;
}

function entries(id, rows) {
  byId(id).replaceChildren(...rows.map(([label, value]) => {
    const row = element("div");
    row.append(element("dt", label), element("dd", value ?? "—"));
    return row;
  }));
}

function metrics(id, values) {
  byId(id).replaceChildren(...values.map(([label, value]) => {
    const card = element("div", null, "metric");
    card.append(element("b", value), element("span", label));
    return card;
  }));
}

function navIcon(path) {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("class", "icon");
  icon.setAttribute("aria-hidden", "true");
  const shape = document.createElementNS(namespace, "path");
  shape.setAttribute("d", path);
  icon.append(shape);
  return icon;
}

function run(action) {
  let running = false;
  return async (event) => {
    event.preventDefault();
    if (running) return;
    running = true;
    byId("status").textContent = "";
    try {
      await action(event);
    } catch (error) {
      byId("status").textContent = error.message;
    } finally {
      running = false;
    }
  };
}

function optionsFrom(id, options, placeholder) {
  const select = byId(id);
  const previous = select.value;
  select.replaceChildren(new Option(placeholder, ""), ...options.map(([value, label]) => new Option(label, value)));
  select.value = options.some(([value]) => value === previous) ? previous : "";
}

export {byId, control, dateLabel, element, entries, metrics, money, navIcon, number, optionsFrom, run, table};
