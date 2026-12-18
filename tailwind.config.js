/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./templates/**/*.html",
    "./**/templates/**/*.html",
    "./static/js/**/*.js",
  ],
  theme: {
    extend: {
      colors: {
        obsidian: "#080B10",
        charcoal: "#111820",
        surface: "#151E28",
        "surface-elevated": "#1A2430",
        lime: {
          DEFAULT: "#B6FF00",
          400: "#C5FF33",
          500: "#B6FF00",
          600: "#9BE000",
        },
        mutedgreen: "#263B22",
        ink: {
          primary: "#F5F7FA",
          secondary: "#929AA5",
          muted: "#646E7A",
        },
      },
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', '"Inter"', '"Manrope"', "system-ui", "sans-serif"],
      },
      borderRadius: {
        card: "16px",
        btn: "12px",
      },
      boxShadow: {
        glow: "0 0 28px rgba(182, 255, 0, 0.14)",
        card: "0 12px 36px rgba(0, 0, 0, 0.45)",
      },
    },
  },
  plugins: [],
};
