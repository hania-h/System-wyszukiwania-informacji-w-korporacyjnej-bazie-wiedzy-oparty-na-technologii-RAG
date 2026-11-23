import { createTheme } from "@mantine/core";

/** Motyw: czarno-biały, mocniej zaokrąglone elementy. */
export const theme = createTheme({
  primaryColor: "dark",
  defaultRadius: "md",
  fontFamily: "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
  headings: { fontWeight: "600" },
  components: {
    Badge: { defaultProps: { radius: "xl", tt: "none", fw: 500, variant: "light" } },
    Paper: { defaultProps: { radius: "lg" } },
    Modal: { defaultProps: { radius: "lg", centered: true } },
    Checkbox: { defaultProps: { radius: "sm" } },
  },
});
