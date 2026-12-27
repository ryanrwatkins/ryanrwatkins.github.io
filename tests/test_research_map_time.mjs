import {test} from "node:test";
import assert from "node:assert/strict";
import {paperYear, withinYear, yearColor} from "../src/research-map-time.js";

test("uses verified CSV dates rather than guessing from URLs", () => {
  const record = {date: "2023-11-02", date_status: "verified", date_type: "preprint_posted", date_source: "https://api.example.org/paper"};
  assert.equal(paperYear(record).year, 2023);
  assert.equal(paperYear({...record, date: "2020"}).year, 2020);
  for (const date of ["2023-02-29", "2023-13-01", "2023-00-01", "garbage"]) {
    assert.equal(paperYear({...record, date}).year, null);
  }
  assert.equal(paperYear({url: "https://arxiv.org/abs/2311.01254v1"}).year, null);
  assert.equal(paperYear({...record, date_status: "review"}).year, null);
  assert.equal(paperYear({...record, date_source: ""}).year, null);
});

test("cutoff includes boundary and treats undated papers explicitly", () => {
  assert.equal(withinYear(2023, 2023, false), true);
  assert.equal(withinYear(2024, 2023, true), false);
  assert.equal(withinYear(null, 2023, true), true);
  assert.equal(withinYear(null, 2023, false), false);
});

test("color scale handles missing dates and a single-year collection", () => {
  assert.equal(yearColor(null, 2020, 2026), "#8b9299");
  assert.notEqual(yearColor(2020, 2020, 2026), yearColor(2026, 2020, 2026));
  assert.equal(yearColor(2020, 2020, 2020).includes("NaN"), false);
});
