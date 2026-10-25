/** Jetons de couleur = variables CSS (src/index.css) → mode jour / nuit et couleur d'accent sans dupliquer les classes. */
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: v("bg"), card: v("card"), line: v("line"), ink: v("ink"), muted: v("muted"), soft: v("soft"),
        side: v("side"), sideline: v("sideline"), sideink: v("sideink"), sidemuted: v("sidemuted"),
        accent: v("accent"), ok: v("ok"), warn: v("warn"), bad: v("bad"), info: v("info"),
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "Segoe UI", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
