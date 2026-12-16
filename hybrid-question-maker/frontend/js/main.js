import { loadConfig } from "./config.js";
import { mount } from "./app.js";

const root = document.getElementById("app");
if (root) void loadConfig().then((cfg) => mount(root, cfg));
