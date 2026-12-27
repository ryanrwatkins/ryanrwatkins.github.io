// CSV-backed, verified public dates only. Blank/review dates stay unknown.
export function paperYear(paper) {
  if (paper.date_status === "verified" && paper.date_source?.startsWith("https://") &&
      /^\d{4}(?:-\d{2}(?:-\d{2})?)?$/.test(paper.date || "")) {
    const parts = paper.date.split("-").map(Number);
    const year = parts[0], month = parts[1] ?? 1, day = parts[2] ?? 1;
    const parsed = new Date(Date.UTC(year, month - 1, day));
    if (year >= 1900 && parsed.getUTCFullYear() === year && parsed.getUTCMonth() === month - 1 && parsed.getUTCDate() === day) {
      return {year, source: paper.date_type === "preprint_posted" ? "First public preprint posting" : "Publication"};
    }
  }
  return {year: null, source: "Year unknown"};
}

export function yearColor(year, min, max) {
  if (year === null) return "#8b9299";
  const fraction = max === min ? 0.5 : Math.max(0, Math.min(1, (year - min) / (max - min)));
  // Sequential light-to-dark blue scale, with a fixed domain across slider changes.
  const start = [198, 219, 239], end = [8, 48, 107];
  return `rgb(${start.map((value, i) => Math.round(value + fraction * (end[i] - value))).join(", ")})`;
}

export function withinYear(year, cutoff, includeUnknown) {
  return year === null ? includeUnknown : year <= cutoff;
}
