import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import declaration from "./extension.json" with { type: "json" };
import { CanvasError, createCanvas, joinSession } from "@github/copilot-sdk/extension";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const htmlPath = path.join(__dirname, "index.html");
const instances = new Map();
const allowedSections = new Set(["overview", "workflow", "evidence", "result"]);

function validateSection(section) {
  if (!allowedSections.has(section)) {
    throw new CanvasError("INVALID_SECTION", "Section must be overview, workflow, evidence, or result.");
  }
}

async function startServer(instanceId) {
  const existing = instances.get(instanceId);
  if (existing?.server) return existing;

  const state = existing || { section: "overview", server: null };
  const server = http.createServer((request, response) => {
    const url = new URL(request.url || "/", "http://127.0.0.1");
    if (request.method === "GET" && url.pathname === "/api/state") {
      response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
      response.end(JSON.stringify({ section: state.section }));
      return;
    }
    if (request.method === "POST" && url.pathname === "/api/state") {
      let body = "";
      request.on("data", chunk => {
        body += chunk;
        if (body.length > 4096) {
          response.writeHead(413);
          response.end();
          request.destroy();
        }
      });
      request.on("end", () => {
        try {
          const input = JSON.parse(body || "{}");
          validateSection(input.section);
          state.section = input.section;
          response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
          response.end(JSON.stringify({ section: state.section }));
        } catch (error) {
          response.writeHead(400, { "content-type": "application/json; charset=utf-8" });
          response.end(JSON.stringify({ error: error?.message || "Invalid request." }));
        }
      });
      return;
    }
    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) {
      try {
        response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
        response.end(fs.readFileSync(htmlPath));
      } catch (error) {
        response.writeHead(500, { "content-type": "text/plain; charset=utf-8" });
        response.end("Unable to load the overview.");
      }
      return;
    }
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    response.end("Not found");
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  state.server = server;
  instances.set(instanceId, state);
  return state;
}

const actionHandlers = {
  show_section: async ({ instanceId, input }) => {
    validateSection(input.section);
    const state = instances.get(instanceId) || await startServer(instanceId);
    state.section = input.section;
    return { section: state.section };
  },
  reset_view: async ({ instanceId }) => {
    const state = instances.get(instanceId) || await startServer(instanceId);
    state.section = "overview";
    return { section: "overview" };
  }
};

await joinSession({
  canvases: declaration.canvases.map(canvas => createCanvas({
    ...canvas,
    actions: canvas.actions.map(action => ({
      ...action,
      handler: actionHandlers[action.name]
    })),
    open: async ({ instanceId }) => {
      const state = await startServer(instanceId);
      const address = state.server.address();
      if (!address || typeof address === "string") {
        throw new CanvasError("SERVER_START_FAILED", "Could not start the overview server.");
      }
      return `http://127.0.0.1:${address.port}/`;
    },
    onClose: async ({ instanceId }) => {
      const state = instances.get(instanceId);
      if (state?.server) {
        await new Promise(resolve => state.server.close(resolve));
        instances.delete(instanceId);
      }
    }
  }))
});
