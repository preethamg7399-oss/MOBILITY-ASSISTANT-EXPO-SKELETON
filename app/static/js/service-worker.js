const CACHE_VERSION = "calleton-pwa-v1";
const STATIC_CACHE = `calleton-static-${CACHE_VERSION}`;
const PAGE_CACHE = `calleton-pages-${CACHE_VERSION}`;

const CORE_ASSETS = [
  "/offline",
  "/manifest.json",
  "/static/css/style.css",
  "/static/js/main.js",
  "/static/js/charts.js",
  "/static/js/reminders.js",
  "/static/js/offline-db.js",
  "/static/js/offline-sync.js",
  "/static/js/offline-page.js",
  "/static/js/doctor-offline.js",
  "/static/js/privops-lab.js",
  "/static/js/testing.js",
  "/static/images/logo.svg",
  "/static/images/exoskeleton-diagram.svg",
  "/static/images/icon-192.png",
  "/static/images/icon-512.png",
];

const OPTIONAL_CDN_ASSETS = [
  "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css",
  "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css",
  "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js",
  "https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(STATIC_CACHE);
      await Promise.all(
        CORE_ASSETS.map((url) =>
          fetch(url, { credentials: "same-origin" })
            .then((res) => {
              if (res && res.ok) return cache.put(url, res);
            })
            .catch(() => {})
        )
      );
      await Promise.all(
        OPTIONAL_CDN_ASSETS.map((url) =>
          fetch(url, { mode: "cors" })
            .then((res) => {
              if (res && res.ok) return cache.put(url, res);
            })
            .catch(() => {})
        )
      );
      await self.skipWaiting();
    })()
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((k) => k !== STATIC_CACHE && k !== PAGE_CACHE)
          .map((k) => caches.delete(k))
      );
      await self.clients.claim();
    })()
  );
});

function fetchWithTimeout(request, timeoutMs = 3500) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Network timeout")), timeoutMs);
    fetch(request)
      .then((res) => {
        clearTimeout(timer);
        resolve(res);
      })
      .catch((err) => {
        clearTimeout(timer);
        reject(err);
      });
  });
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);

  // Never cache live API probes/endpoints
  if (url.origin === self.location.origin && url.pathname.startsWith("/api/")) {
    return;
  }

  // Page navigations: Network-First with timeout -> Page Cache -> /offline shell
  if (req.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          const netRes = await fetchWithTimeout(req, 3500);
          if (netRes && netRes.ok && !netRes.redirected && netRes.type === "basic") {
            const pCache = await caches.open(PAGE_CACHE);
            pCache.put(req, netRes.clone()).catch(() => {});
          }
          return netRes;
        } catch (_) {
          const cachedPage = await caches.match(req);
          if (cachedPage) return cachedPage;
          const offlineFallback = await caches.match("/offline");
          if (offlineFallback) return offlineFallback;
          return new Response(
            "<h1>CALLETON Offline</h1><p>Open <a href='/offline'>/offline</a> when previously cached.</p>",
            { status: 503, headers: { "Content-Type": "text/html" } }
          );
        }
      })()
    );
    return;
  }

  // Static assets & CDN styles/scripts: Cache-First, updating silently in background
  event.respondWith(
    (async () => {
      const cached = await caches.match(req);
      if (cached) {
        fetch(req)
          .then(async (fresh) => {
            if (fresh && (fresh.ok || fresh.type === "opaque")) {
              const sCache = await caches.open(STATIC_CACHE);
              sCache.put(req, fresh).catch(() => {});
            }
          })
          .catch(() => {});
        return cached;
      }
      try {
        const netRes = await fetch(req);
        if (netRes && (netRes.ok || netRes.type === "opaque")) {
          const sCache = await caches.open(STATIC_CACHE);
          sCache.put(req, netRes.clone()).catch(() => {});
        }
        return netRes;
      } catch (_) {
        return new Response("", { status: 504 });
      }
    })()
  );
});

// Best-effort Background Sync hook (foreground sync handles unsupported browsers reliably)
self.addEventListener("sync", (event) => {
  if (event.tag === "calleton-wins-sync") {
    event.waitUntil(
      self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
        clients.forEach((c) => c.postMessage({ type: "TRIGGER_WINS_SYNC" }));
      })
    );
  }
});

