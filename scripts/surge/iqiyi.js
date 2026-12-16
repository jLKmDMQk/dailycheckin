/**
 * Surge 独立抓包脚本：爱奇艺 -> 青龙 IQIYI_COOKIE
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
 * - env_name         : 可选，覆盖默认写入的青龙环境变量名 (默认 IQIYI_COOKIE)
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
    title: "爱奇艺",
    envName: "IQIYI_COOKIE",
    remarks: "爱奇艺自动抓取",
    extract(cookie, cMap) {
      const q = parseQuery(url);
      const pickQ = (...names) => {
        for (const n of names) {
          if (q[n]) return q[n].trim();
          const lower = n.toLowerCase();
          for (const k of Object.keys(q)) {
            if (k.toLowerCase() === lower && q[k]) return q[k].trim();
          }
        }
        return "";
      };

      const cookieP1 = getCookieCI(cMap, "P00001");
      const p00001 = cookieP1 || pickQ("P00001", "authcookie", "psp_cki");
      if (!p00001 || p00001.length < 16) return null;

      let finalCookie = cookie;
      const extras = [];
      if (!cookieP1) extras.push(`P00001=${p00001}`);
      const qP3 = pickQ("P00003", "psp_uid", "uid");
      if (!getCookieCI(cMap, "P00003") && !getCookieCI(cMap, "P00010") && qP3) {
        extras.push(`P00003=${qP3}`);
      }
      const qDfp = pickQ("__dfp", "dfp");
      if (!getCookieCI(cMap, "__dfp") && !getCookieCI(cMap, "dfp") && qDfp) {
        extras.push(`__dfp=${qDfp}`);
      }
      const qQyid = pickQ("QC005", "qyid", "device_id");
      if (!getCookieCI(cMap, "QC005") && !getCookieCI(cMap, "__uuid") && qQyid) {
        extras.push(`QC005=${qQyid}`);
      }
      if (extras.length > 0) {
        finalCookie = cookie ? `${cookie}; ${extras.join("; ")}` : extras.join("; ");
      }

      const safeCookie = stripAmpersandCookies(finalCookie);
      const mergedMap = parseCookies(safeCookie);
      if (!getCookieCI(mergedMap, "P00001")) return null;
      const hasP2 = Boolean(getCookieCI(mergedMap, "P00002"));
      const hasP3 = Boolean(getCookieCI(mergedMap, "P00003") || getCookieCI(mergedMap, "P00010"));
      const hasDfp = Boolean(getCookieCI(mergedMap, "__dfp") || getCookieCI(mergedMap, "dfp"));
      const hasQyid = Boolean(getCookieCI(mergedMap, "QC005") || getCookieCI(mergedMap, "__uuid"));
      const richness = 1 + (hasP2 ? 1 : 0) + (hasP3 ? 1 : 0) + (hasDfp ? 1 : 0) + (hasQyid ? 1 : 0);
      return {
        value: safeCookie,
        coreKey: p00001,
        richness,
        status: `P00001: ✅ | P00003: ${hasP3 ? "✅" : "⚠️"} | __dfp: ${hasDfp ? "✅" : "⚠️"}`,
      };
    },
  };

  const args = parseArgs();
  const siteKey = "iqiyi";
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
