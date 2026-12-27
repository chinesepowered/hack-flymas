import "@fontsource/kiwi-maru/latin-500.css";
import "@fontsource-variable/atkinson-hyperlegible-next/index.css";
import "./styles.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./app";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
