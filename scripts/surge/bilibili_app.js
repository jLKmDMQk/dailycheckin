/**
 * Surge 独立抓包脚本：哔哩哔哩App -> 青龙 BILI_ACCESS_KEY
 * 配合 scripts/surge/surge_ql_cookie.sgmodule 与 scripts/ql_*.py 使用。
 *
 * 安全说明：
 *   - 不配置青龙参数时仅本地通知/复制；
 *   - 配置后仅向你自己填写的 ql_url 发起青龙 Open API 请求，不向任何第三方发送数据。
 *
 * ===== 参数说明 (argument) =====
 * - ql_url           : 青龙面板地址，例如 http://192.168.1.10:5700 (留空则仅本地复制)
 * - ql_client_id     : 青龙应用 Client ID (权限只需勾选「环境变量」)
 * - ql_client_secret : 青龙应用 Client Secret
 * - env_name         : 可选，覆盖默认写入的青龙环境变量名 (默认 BILI_ACCESS_KEY)
 * - remarks          : 可选，覆盖默认变量备注 (多账号可用不同备注区分)
 */

(function () {
  if (typeof $request === "undefined" || !$request || !$request.url) {
    $done({});
    return;
  }

  const DEDUP_WINDOW_MS = 60 * 1000;
  const headers = $request.headers || {};
  const url = $request.url;
  const body = typeof $request.body === "string" ? $request.body : "";
  const hasResponse = typeof $response !== "undefined" && Boolean($response);
  const respStatus = hasResponse && typeof $response.status === "number" ? $response.status : 0;
  const respBody = hasResponse && typeof $response.body === "string" ? $response.body : "";

  function pickHeader(name) {
    const target = name.toLowerCase();
    for (const k of Object.keys(headers)) {
      if (k.toLowerCase() === target) {
        return String(headers[k] || "").trim();
      }
    }
    return "";
  }

  function parseJsonSafe(str) {
    if (!str) return null;
    try {
      return JSON.parse(str);
    } catch (_) {
      return null;
    }
  }

  function parseArgs() {
    if (typeof $argument === "undefined" || !$argument) return {};
    if (typeof $argument === "object") return $argument;
    const raw = String($argument).trim().replace(/^["']|["']$/g, "");
    const out = {};
    for (const part of raw.split("&")) {
      if (!part) continue;
      const eq = part.indexOf("=");
      if (eq < 0) continue;
      const k = decodeURIComponent(part.slice(0, eq).trim());
      const v = decodeURIComponent(part.slice(eq + 1).trim());
      if (k) out[k] = v;
    }
    return out;
  }

  function parseQuery(u) {
    const out = {};
    const qIdx = u.indexOf("?");
    if (qIdx < 0) return out;
    const qs = u.slice(qIdx + 1).split("#")[0];
    for (const part of qs.split("&")) {
      if (!part) continue;
      const eq = part.indexOf("=");
      const k = eq >= 0 ? decodeURIComponent(part.slice(0, eq)) : decodeURIComponent(part);
      const v = eq >= 0 ? decodeURIComponent(part.slice(eq + 1)) : "";
      if (k) out[k] = v;
    }
    return out;
  }

  function normalizeCookie(raw) {
    if (!raw) return "";
    return String(raw)
      .split(/\r?\n/)
      .flatMap((line) => line.replace(/^\s*cookie\s*:\s*/i, "").split(";"))
      .map((s) => s.trim())
      .filter(Boolean)
      .join("; ");
  }

  function parseCookies(cookieStr) {
    const map = {};
    const normalized = normalizeCookie(cookieStr);
    if (!normalized) return map;
    for (const chunk of normalized.split(";")) {
      const idx = chunk.indexOf("=");
      if (idx <= 0) continue;
      const k = chunk.slice(0, idx).trim();
      const v = chunk.slice(idx + 1).trim();
      if (k) map[k] = v;
    }
    return map;
  }

  function getCookieCI(cookieMap, targetKey) {
    if (cookieMap[targetKey]) return cookieMap[targetKey];
    const lower = targetKey.toLowerCase();
    for (const k of Object.keys(cookieMap)) {
      if (k.toLowerCase() === lower) return cookieMap[k];
    }
    return "";
  }

  function stripAmpersandCookies(cookieStr) {
    if (!cookieStr || !cookieStr.includes("&")) return cookieStr;
    return cookieStr
      .split(";")
      .map((s) => s.trim())
      .filter((s) => s && !s.includes("&"))
      .join("; ");
  }

  function httpRequest(method, options) {
    return new Promise((resolve, reject) => {
      const fn = $httpClient[method.toLowerCase()];
      if (typeof fn !== "function") {
        reject(new Error(`Surge 不支持 $httpClient.${method}`));
        return;
      }
      fn(options, (err, resp, respBody) => {
        if (err) {
          reject(new Error(String(err)));
          return;
        }
        resolve({
          status: resp ? resp.status : 0,
          body: respBody || "",
          json: parseJsonSafe(respBody),
        });
      });
    });
  }

  async function syncToQinglong(cfg, defaultEnvName, defaultRemarks, envValue, dynamicRemarks) {
    const baseUrl = String(cfg.ql_url || "").trim().replace(/\/+$/, "");
    const clientId = String(cfg.ql_client_id || "").trim();
    const clientSecret = String(cfg.ql_client_secret || "").trim();
    const envName = String(cfg.env_name || defaultEnvName).trim() || defaultEnvName;
    const remarks = String(cfg.remarks || dynamicRemarks || defaultRemarks).trim();
    const strictRemarks = Boolean(cfg.remarks || dynamicRemarks);

    if (!baseUrl || !clientId || !clientSecret) {
      return { synced: false, skipped: true, envName, remarks, msg: "未配置青龙 API 参数" };
    }
    if (!/^https?:\/\//i.test(baseUrl)) {
      return { synced: false, skipped: false, envName, remarks, msg: "ql_url 必须以 http:// 或 https:// 开头" };
    }

    const tokenUrl =
      `${baseUrl}/open/auth/token?client_id=${encodeURIComponent(clientId)}` +
      `&client_secret=${encodeURIComponent(clientSecret)}`;
    const tokenRes = await httpRequest("get", { url: tokenUrl, timeout: 10 });
    const token = tokenRes.json && tokenRes.json.data && tokenRes.json.data.token;
    if (!token) {
      const errMsg = (tokenRes.json && tokenRes.json.message) || `HTTP ${tokenRes.status}`;
      return { synced: false, skipped: false, envName, remarks, msg: `青龙鉴权失败 (${errMsg})` };
    }

    const authHeaders = {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };

    const listUrl = `${baseUrl}/open/envs?searchValue=${encodeURIComponent(envName)}`;
    const listRes = await httpRequest("get", { url: listUrl, headers: authHeaders, timeout: 10 });
    if (!listRes.json || listRes.json.code !== 200 || !Array.isArray(listRes.json.data)) {
      const errMsg = (listRes.json && listRes.json.message) || `HTTP ${listRes.status}`;
      return { synced: false, skipped: false, envName, remarks, msg: `查询青龙变量失败 (${errMsg})` };
    }

    const sameName = listRes.json.data.filter((item) => item && item.name === envName);
    let target = null;
    if (strictRemarks) {
      const targetLower = remarks.toLowerCase();
      target =
        sameName.find((item) => String(item.remarks || "").trim().toLowerCase() === targetLower) || null;
    } else if (sameName.length > 0) {
      target = sameName[0];
    }

    if (target) {
      const idKey = target.id !== undefined ? "id" : "_id";
      const targetId = target[idKey];
      const updateBody = {
        [idKey]: targetId,
        name: envName,
        value: envValue,
        remarks: target.remarks || remarks,
      };
      const putRes = await httpRequest("put", {
        url: `${baseUrl}/open/envs`,
        headers: authHeaders,
        body: JSON.stringify(updateBody),
        timeout: 10,
      });
      if (!putRes.json || putRes.json.code !== 200) {
        const errMsg = (putRes.json && putRes.json.message) || `HTTP ${putRes.status}`;
        return { synced: false, skipped: false, envName, remarks, msg: `更新青龙变量失败 (${errMsg})` };
      }
      if (target.status === 1 && targetId !== undefined) {
        try {
          await httpRequest("put", {
            url: `${baseUrl}/open/envs/enable`,
            headers: authHeaders,
            body: JSON.stringify([targetId]),
            timeout: 10,
          });
        } catch (_) {
          // 启用失败不影响已更新的变量值
        }
      }
      return { synced: true, skipped: false, envName, remarks, msg: `已更新青龙变量 ${envName}` };
    }

    const postRes = await httpRequest("post", {
      url: `${baseUrl}/open/envs`,
      headers: authHeaders,
      body: JSON.stringify([{ name: envName, value: envValue, remarks }]),
      timeout: 10,
    });
    if (!postRes.json || postRes.json.code !== 200) {
      const errMsg = (postRes.json && postRes.json.message) || `HTTP ${postRes.status}`;
      return { synced: false, skipped: false, envName, remarks, msg: `新增青龙变量失败 (${errMsg})` };
    }
    return { synced: true, skipped: false, envName, remarks, msg: `已新增青龙变量 ${envName}` };
  }

  const SITE = {
    title: "哔哩哔哩App",
    envName: "BILI_ACCESS_KEY",
    remarks: "哔哩哔哩App自动抓取",
    extract(cookie, cMap) {
      function decodeB64Bytes(b64) {
        const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        const clean = String(b64 || "")
          .replace(/-/g, "+")
          .replace(/_/g, "/")
          .replace(/[^A-Za-z0-9+/]/g, "");
        const out = [];
        let buf = 0;
        let bits = 0;
        for (let i = 0; i < clean.length; i++) {
          const val = chars.indexOf(clean[i]);
          if (val < 0) continue;
          buf = (buf << 6) | val;
          bits += 6;
          if (bits >= 8) {
            bits -= 8;
            out.push((buf >> bits) & 0xff);
          }
        }
        return out;
      }
      function decodeBiliMetaBin(b64) {
        const out = {};
        const bytes = decodeB64Bytes(b64);
        let i = 0;
        function readVarint() {
          let res = 0;
          let shift = 0;
          while (i < bytes.length && shift < 35) {
            const b = bytes[i++];
            res += (b & 0x7f) * Math.pow(2, shift);
            if ((b & 0x80) === 0) return res;
            shift += 7;
          }
          return res;
        }
        while (i < bytes.length) {
          const tag = readVarint();
          const field = tag >>> 3;
          const wire = tag & 7;
          if (wire === 0) {
            const v = readVarint();
            if (field === 4 && v > 0) out.build = String(v);
          } else if (wire === 2) {
            const len = readVarint();
            if (len < 0 || i + len > bytes.length) break;
            let s = "";
            for (let j = 0; j < len; j++) s += String.fromCharCode(bytes[i + j]);
            i += len;
            if (field === 1) out.access_key = s.trim();
            else if (field === 2) out.mobi_app = s.trim();
            else if (field === 6) out.buvid = s.trim();
            else if (field === 7) out.platform = s.trim();
          } else if (wire === 5) {
            i += 4;
          } else if (wire === 1) {
            i += 8;
          } else {
            break;
          }
        }
        return out;
      }

      const urlNoQuery = url.split("?")[0];
      let q = {};
      try {
        q = parseQuery(url);
      } catch (_) {
        q = {};
      }
      const authHeader = pickHeader("authorization");
      const metaBinRaw = pickHeader("x-bili-metadata-bin");
      const metaBin = metaBinRaw ? decodeBiliMetaBin(metaBinRaw) : {};
      const headerKeys = Object.keys(headers).map((k) => k.toLowerCase());
      const queryKeys = Object.keys(q);
      const authScheme = authHeader ? authHeader.split(/\s+/)[0] : "";

      const validTokenRe = /^[A-Za-z0-9._~+\/=-]{16,512}$/;
      let accessKey = String(q.access_key || "").trim();
      let src = "query";
      if (!validTokenRe.test(accessKey)) {
        accessKey = "";
      }
      if (!accessKey && authHeader) {
        const m = authHeader.match(/^(?:identify_v1|bearer)\s+([A-Za-z0-9._~+\/=-]{16,512})$/i);
        if (m) {
          accessKey = m[1].trim();
          src = "header";
        }
      }
      if (!accessKey && metaBin.access_key && validTokenRe.test(metaBin.access_key)) {
        accessKey = metaBin.access_key;
        src = "meta_bin";
      }

      console.log(
        `[bilibili_app] hit ${urlNoQuery} | q=[${queryKeys.join(",")}] | h=[${headerKeys.join(",")}] | auth=${authScheme || "none"} | metaBin=${Boolean(metaBinRaw)} | matched=${accessKey ? `${src}(len=${accessKey.length})` : "no"}`
      );

      if (!accessKey) return null;
      const appkey = String(q.appkey || "").trim();
      const hdrAppKey = pickHeader("app-key").toLowerCase();
      const mobiApp =
        String(q.mobi_app || "").trim() ||
        metaBin.mobi_app ||
        (hdrAppKey === "iphone" || hdrAppKey === "android" ? hdrAppKey : "");
      const platform =
        String(q.platform || "").trim() ||
        metaBin.platform ||
        (mobiApp === "iphone" ? "ios" : mobiApp === "android" ? "android" : "");
      const build = String(q.build || "").trim() || metaBin.build || "";
      const buvid =
        pickHeader("buvid") ||
        metaBin.buvid ||
        String(q.buvid || "").trim() ||
        getCookieCI(cMap, "buvid3");
      const ua = pickHeader("user-agent");
      const payload = { access_key: accessKey };
      if (appkey) payload.appkey = appkey;
      if (mobiApp) payload.mobi_app = mobiApp;
      if (platform) payload.platform = platform;
      if (build) payload.build = build;
      if (buvid) payload.buvid = buvid;
      if (ua) payload.ua = ua;
      return {
        value: JSON.stringify(payload),
        coreKey: accessKey,
        richness:
          2 +
          (src === "query" ? 1 : 0) +
          (appkey ? 1 : 0) +
          (mobiApp ? 1 : 0) +
          (platform ? 1 : 0) +
          (build ? 1 : 0) +
          (buvid ? 1 : 0) +
          (ua ? 1 : 0),
        status: `access_key(${src}): ✅ | appkey: ${appkey ? "✅" : "默认"} | buvid: ${buvid ? "✅" : "⚠️"} | UA: ${ua ? "✅" : "默认"}`,
      };
    },
  };

  const args = parseArgs();
  const siteKey = "bilibili_app";
  const siteCfg = SITE;

  const rawCookie = normalizeCookie(pickHeader("cookie"));
  const cookieMap = parseCookies(rawCookie);
  const extracted = siteCfg.extract(rawCookie, cookieMap);
  if (!extracted || !extracted.value) {
    $done({});
    return;
  }

  const storeKey = extracted.accountKey
    ? `ql_site_cookie_v1_${siteKey}_${extracted.accountKey}`
    : `ql_site_cookie_v1_${siteKey}`;
  const prev = parseJsonSafe($persistentStore.read(storeKey)) || {};
  const now = Date.now();
  const withinWindow = now - (prev.ts || 0) < DEDUP_WINDOW_MS;
  const extraKey = Array.isArray(extracted.extraEnvs)
    ? extracted.extraEnvs
        .filter((e) => e && e.envName && e.value)
        .map((e) => `${e.envName}=${e.value}`)
        .join("\n")
    : "";
  const prevRichness = prev.richness || 0;
  const sameOrPoorer =
    prevRichness > extracted.richness ||
    (prevRichness === extracted.richness && (prev.extraKey || "") === extraKey);
  if (withinWindow && prev.coreKey === extracted.coreKey && sameOrPoorer) {
    if (siteKey === "bilibili_app") {
      console.log(`[bilibili_app] dedup skipped (richness=${extracted.richness} <= ${prevRichness} within 60s)`);
    }
    $done({});
    return;
  }

  $persistentStore.write(
    JSON.stringify({
      coreKey: extracted.coreKey,
      richness: extracted.richness,
      extraKey,
      ts: now,
    }),
    storeKey
  );

  const qlEnvValue = extracted.value;
  const targetEnvName = String(args.env_name || siteCfg.envName).trim() || siteCfg.envName;

  console.log(`========== ${siteCfg.title} 青龙 ${targetEnvName} ==========`);
  console.log(qlEnvValue);
  if (Array.isArray(extracted.extraEnvs) && extracted.extraEnvs.length > 0) {
    for (const extra of extracted.extraEnvs) {
      if (extra && extra.envName && extra.value) {
        console.log(`---------- ${extra.envName} ----------`);
        console.log(extra.value);
      }
    }
  }
  console.log("================================================");

  (async () => {
    try {
      const syncRes = await syncToQinglong(
        args,
        siteCfg.envName,
        siteCfg.remarks,
        qlEnvValue,
        extracted.remarks || ""
      );
      if (syncRes.synced) {
        if (
          (!args.env_name || args.env_name === siteCfg.envName) &&
          Array.isArray(extracted.extraEnvs) &&
          extracted.extraEnvs.length > 0
        ) {
          const syncedExtras = [];
          for (const extra of extracted.extraEnvs) {
            if (!extra || !extra.envName || !extra.value) continue;
            try {
              const extraCfg = Object.assign({}, args, {
                env_name: extra.envName,
                remarks: "",
              });
              const extraRes = await syncToQinglong(
                extraCfg,
                extra.envName,
                extra.remarks || `${siteCfg.remarks} (${extra.envName})`,
                extra.value,
                ""
              );
              if (extraRes.synced) syncedExtras.push(extra.envName);
            } catch (_) {
              // 附加变量同步失败不影响主变量结果
            }
          }
          if (syncedExtras.length > 0) {
            syncRes.msg = `${syncRes.msg} + ${syncedExtras.join(", ")}`;
          }
        }
        const remarkTag = extracted.remarks ? ` (${extracted.remarks})` : "";
        $notification.post(
          `${siteCfg.title}抓包并写入青龙成功${remarkTag}`,
          `${syncRes.msg} | ${extracted.status}`,
          "青龙环境变量已自动更新，抓完后可关闭抓包模块（点此通知仍可复制备份）。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else if (syncRes.skipped) {
        $notification.post(
          `${siteCfg.title}抓包成功`,
          extracted.status,
          "点此通知复制到剪贴板，或在 Surge 模块参数配置青龙地址/密钥开启自动写入。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else {
        $notification.post(
          `${siteCfg.title}抓包成功，青龙写入失败`,
          `${syncRes.msg} | ${extracted.status}`,
          `点此通知可复制 Cookie 手动粘贴到青龙 ${syncRes.envName}。`,
          { action: "clipboard", text: qlEnvValue }
        );
      }
    } catch (err) {
      $notification.post(
        `${siteCfg.title}抓包成功，青龙写入异常`,
        String(err && err.message ? err.message : err),
        `请确认 Surge 能访问青龙地址；点此通知可复制 Cookie 手动粘贴到青龙 ${targetEnvName}。`,
        { action: "clipboard", text: qlEnvValue }
      );
    } finally {
      $done({});
    }
  })();
})();
