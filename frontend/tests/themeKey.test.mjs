// The Design step's "has the design changed?" check (node --test; Node reads the .ts directly).
import assert from "node:assert/strict";
import { test } from "node:test";
import { themeKey } from "../src/themeKey.ts";

// A design as the PDF proposal returns it (the theme's own key order) ...
const proposal = {
  colors: { primary: "#0563C1", secondary: "#17153B", text: "#14151F", muted: "#5F6477", background: "#FFFFFF",
    surface: "#F8F8FA", border: "#E4E6EC", header_bg: "#FFFFFF", header_text: "#14151F" },
  typography: { heading_font: "Roboto", body_font: "Roboto", base_size: 16 },
  spacing: "normal",
  header: { style: "light", show_company_name: true },
  logo: null,
  footer: { show_powered_by: false },
};
// ... and the same design saved as a report's design: Postgres (jsonb) hands its keys back reordered.
const saved = {
  colors: { text: "#14151F", muted: "#5F6477", border: "#E4E6EC", primary: "#0563C1", surface: "#F8F8FA",
    header_bg: "#FFFFFF", secondary: "#17153B", background: "#FFFFFF", header_text: "#14151F" },
  typography: { base_size: 16, body_font: "Roboto", heading_font: "Roboto" },
  spacing: "normal",
  header: { style: "light", show_company_name: true },
  logo: null,
  footer: { show_powered_by: false },
};

test("the same design in another key order is the same design", () => {
  assert.notEqual(JSON.stringify(proposal), JSON.stringify(saved));   // what the old check compared
  assert.equal(themeKey(proposal), themeKey(saved));
});

test("a changed colour or font is a change, and changing it back is not", () => {
  const edited = structuredClone(saved);
  edited.colors.primary = "#8E24AA";
  assert.notEqual(themeKey(edited), themeKey(proposal));
  edited.colors.primary = "#0563C1";
  assert.equal(themeKey(edited), themeKey(proposal));
  edited.typography.body_font = "Lato";
  assert.notEqual(themeKey(edited), themeKey(proposal));
});

test("a setting present on one side only is a change", () => {
  const withLogo = { ...saved, logo: { key: "assets/logo.png", alt: "" } };
  assert.notEqual(themeKey(withLogo), themeKey(proposal));
  const { footer: _footer, ...noFooter } = saved;
  assert.notEqual(themeKey(noFooter), themeKey(proposal));
});

test("lists keep their order", () => {
  assert.notEqual(themeKey({ fonts: ["A", "B"] }), themeKey({ fonts: ["B", "A"] }));
});
