/**
 * Surge 通用脚本：自动抓取多站点 Cookie 并写入青龙面板环境变量
 * 配合 scripts/surge_ql_cookie.sgmodule 与 scripts/ql_*.py 使用。
 * 支持站点 (通过 argument 的 site 参数指定):
 *   - v2ex     -> V2EX_COOKIE   (V2EX)
 *   - iqiyi    -> IQIYI_COOKIE  (爱奇艺)
 *   - smzdm    -> SMZDM_COOKIE  (什么值得买)
 *   - enshan   -> ENSHAN_COOKIE (恩山无线论坛)
 *   - nga      -> NGA_COOKIE    (NGA 玩家社区，支持 Cookie 与 App POST 表单双提取)
 *   - bilibili     -> BILI_COOKIE         (哔哩哔哩，同时自动同步匹配 BILI_UA)
 *   - bilibili_app -> BILI_ACCESS_KEY     (哔哩哔哩 App 登录态 access_key，用于 App 分享通道)
 *   - wps      -> WPS_COOKIE    (WPS)
 *   - macked   -> MACKED_COOKIE (MacKed)
 *   - nodeseek -> NS_COOKIE     (NodeSeek)
 *   - deepflood-> DF_COOKIE     (DeepFlood)
 *   - naixi        -> NAIXI_COOKIE        (奶昔论坛)
 *   - aliyunpan    -> ALIYUN_REFRESH_TOKEN (阿里云盘)
 *   - qqmusic      -> QQMUSIC_COOKIE      (QQ 音乐)
 *   - mishop       -> MISHOP_COOKIE       (小米商城)
 *   - youpin       -> YOUPIN_COOKIE       (小米有品)
 *   - geelygalaxy  -> GEELY_GALAXY_TOKEN  (吉利银河)
 *   - geelygric    -> GEELY_GRIC_AUTH     (吉利 GRIC 车况接口探测)
 *
 * 安全说明：
 *   - 不配置青龙参数时仅本地通知/复制；
 *   - 配置后仅向你自己填写的 ql_url 发起青龙 Open API 请求，不向任何第三方发送数据。
 *
 * ===== 参数说明 (argument) =====
 * - site             : 站点标识 (v2ex/iqiyi/smzdm/enshan/nga/bilibili/bilibili_app/wps/macked/nodeseek/deepflood/naixi/aliyunpan/qqmusic/mishop/youpin/geelygalaxy/geelygric)
 * - ql_url           : 青龙面板地址，例如 http://192.168.1.10:5700 (留空则仅本地复制)
 * - ql_client_id     : 青龙应用 Client ID (权限只需勾选「环境变量」)
 * - ql_client_secret : 青龙应用 Client Secret
 * - env_name         : 可选，覆盖默认写入的青龙环境变量名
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

  function extractV2exUsername(html, pageUrl) {
    if (!html) return "";
    const lower = html.toLowerCase();
    const badMarkers = [
      "你要查看的页面需要先登录",
      "you need to sign in first",
      "两步验证",
      "two-step verification",
      "_cf_chl_opt",
      "cf-turnstile",
      "verifying you are human",
    ];
    if (badMarkers.some((m) => lower.includes(m))) {
      return null; // 明确为未登录/风控页
    }

    const patterns = [
      /<a\s+href=["']\/member\/([A-Za-z0-9_-]+)["'][^>]*class=["'][^"']*\btop\b/i,
      /<a\s+class=["'][^"']*\btop\b[^"']*["'][^>]*href=["']\/member\/([A-Za-z0-9_-]+)["']/i,
      /<a\s+href=["']\/member\/([A-Za-z0-9_-]+)["'][^>]*class=["'][^"']*\bmenu-item\b/i,
      /<a\s+class=["'][^"']*\bmenu-item\b[^"']*["'][^>]*href=["']\/member\/([A-Za-z0-9_-]+)["']/i,
      /<span\s+class=["']bigger["']>\s*<a\s+href=["']\/member\/([A-Za-z0-9_-]+)["']/i,
    ];
    for (const re of patterns) {
      const m = html.match(re);
      if (m && m[1]) return m[1].trim();
    }

    const topBlock = html.match(/id=["'](?:Top|menu-body)["'][\s\S]{0,2000}/i);
    if (topBlock) {
      const m = topBlock[0].match(/href=["']\/member\/([A-Za-z0-9_-]+)["']/i);
      if (m && m[1]) return m[1].trim();
    }

    if (/\/(mission\/daily|balance|settings|notifications)(\/|\?|$)/i.test(pageUrl)) {
      const m = html.match(/href=["']\/member\/([A-Za-z0-9_-]+)["']/i);
      if (m && m[1]) return m[1].trim();
    }
    return "";
  }

  function parseBodyField(rawBody, fieldName) {
    if (!rawBody) return "";
    // 1. multipart/form-data: Content-Disposition: form-data; name="fieldName"\r\n\r\nVALUE\r\n--
    const mpRe = new RegExp(
      `name=["']${fieldName}["']\\s*(?:;[^\\r\\n]*)?\\r?\\n\\r?\\n([^\\r\\n]+)`,
      "i"
    );
    const mpMatch = rawBody.match(mpRe);
    if (mpMatch && mpMatch[1]) {
      return mpMatch[1].trim();
    }
    // 2. application/x-www-form-urlencoded: fieldName=VALUE
    const urlRe = new RegExp(`(?:^|&)${fieldName}=([^&]+)`, "i");
    const urlMatch = rawBody.match(urlRe);
    if (urlMatch && urlMatch[1]) {
      try {
        return decodeURIComponent(urlMatch[1].trim());
      } catch (_) {
        return urlMatch[1].trim();
      }
    }
    return "";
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

  const SITES = {
    v2ex: {
      title: "V2EX",
      envName: "V2EX_COOKIE",
      remarks: "V2EX自动抓取",
      extract(cookie, cMap) {
        const a2 = getCookieCI(cMap, "A2");
        if (!a2) return null;
        if (hasResponse && respStatus && respStatus !== 200) return null;

        let username = "";
        if (hasResponse && respBody) {
          const parsedUser = extractV2exUsername(respBody, url);
          if (parsedUser === null) return null; // 未登录或风控拦截页，不覆盖有效 Cookie
          username = parsedUser;
        }

        const safeCookie = stripAmpersandCookies(cookie);
        const hasPb3 = Boolean(getCookieCI(cMap, "PB3_SESSION"));
        const accountRemarks = username ? `V2EX - ${username}` : "";
        return {
          value: safeCookie,
          coreKey: a2,
          accountKey: username ? username.toLowerCase() : "",
          remarks: accountRemarks,
          richness: (hasPb3 ? 2 : 1) + (username ? 1 : 0),
          status: username
            ? `账号: ${username} | A2: ✅ | PB3: ${hasPb3 ? "✅" : "⚠️"}`
            : `A2: ✅ | PB3_SESSION: ${hasPb3 ? "✅" : "⚠️"}`,
        };
      },
    },
    iqiyi: {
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
    },
    smzdm: {
      title: "什么值得买",
      envName: "SMZDM_COOKIE",
      remarks: "什么值得买自动抓取",
      extract(cookie, cMap) {
        const sess = getCookieCI(cMap, "sess");
        if (!sess) return null;
        const hasToken = Boolean(getCookieCI(cMap, "token"));
        const hasDeviceId = Boolean(getCookieCI(cMap, "device_id") || getCookieCI(cMap, "smzdm_id"));
        return {
          value: cookie,
          coreKey: sess,
          richness: 1 + (hasToken ? 1 : 0) + (hasDeviceId ? 1 : 0),
          status: `sess: ✅ | token: ${hasToken ? "✅" : "⚠️"}`,
        };
      },
    },
    enshan: {
      title: "恩山无线论坛",
      envName: "ENSHAN_COOKIE",
      remarks: "恩山无线论坛自动抓取",
      extract(cookie, cMap) {
        let authVal = "";
        let hasSaltkey = false;
        for (const k of Object.keys(cMap)) {
          if (/_auth$/i.test(k) && cMap[k]) authVal = cMap[k];
          if (/_saltkey$/i.test(k) && cMap[k]) hasSaltkey = true;
        }
        if (!authVal) return null;
        return {
          value: cookie,
          coreKey: authVal,
          richness: hasSaltkey ? 2 : 1,
          status: `*_auth: ✅ | *_saltkey: ${hasSaltkey ? "✅" : "⚠️"}`,
        };
      },
    },
    nga: {
      title: "NGA",
      envName: "NGA_COOKIE",
      remarks: "NGA自动抓取",
      extract(cookie, cMap) {
        let uid = getCookieCI(cMap, "ngaPassportUid");
        let cid = getCookieCI(cMap, "ngaPassportCid");
        let finalCookie = cookie;
        let richness = 2;

        if (!uid || !cid) {
          const bodyUid = parseBodyField(body, "access_uid");
          const bodyToken = parseBodyField(body, "access_token");
          if (bodyUid && bodyToken) {
            uid = bodyUid;
            cid = bodyToken;
            finalCookie = `ngaPassportUid=${uid}; ngaPassportCid=${cid}`;
            richness = 1;
          }
        }
        if (!uid || !cid) return null;
        return {
          value: finalCookie,
          coreKey: `${uid}:${cid}`,
          richness,
          status: `UID: ${uid} | Cid: ✅`,
        };
      },
    },
    bilibili: {
      title: "哔哩哔哩",
      envName: "BILI_COOKIE",
      remarks: "哔哩哔哩自动抓取",
      extract(cookie, cMap) {
        const safeCookie = stripAmpersandCookies(cookie);
        const safeMap = parseCookies(safeCookie);
        const sessdata = getCookieCI(safeMap, "SESSDATA");
        const jct = getCookieCI(safeMap, "bili_jct");
        if (!sessdata || !jct) return null;
        const hasUid = Boolean(getCookieCI(safeMap, "DedeUserID"));
        const hasUidMd5 = Boolean(getCookieCI(safeMap, "DedeUserID__ckMd5"));
        const hasBuvid3 = Boolean(getCookieCI(safeMap, "buvid3"));
        const hasBuvid4 = Boolean(getCookieCI(safeMap, "buvid4"));
        const hasBnut = Boolean(getCookieCI(safeMap, "b_nut"));
        const hasUuid = Boolean(getCookieCI(safeMap, "_uuid"));
        const hasTicket = Boolean(getCookieCI(safeMap, "bili_ticket"));
        const hasBlsid = Boolean(getCookieCI(safeMap, "b_lsid"));
        const hasBuvidFp = Boolean(getCookieCI(safeMap, "buvid_fp"));
        const ua = pickHeader("user-agent");
        const devFlags = [
          hasBuvid3 ? "3✅" : "3⚠️",
          hasBuvid4 ? "4✅" : "4⚠️",
          hasBnut ? "nut✅" : "nut⚠️",
          hasUuid ? "uuid✅" : "uuid⚠️",
          hasTicket ? "ticket✅" : "ticket⚠️",
        ].join("/");
        return {
          value: safeCookie,
          coreKey: `${sessdata}:${jct}`,
          richness:
            2 +
            (hasUid ? 1 : 0) +
            (hasUidMd5 ? 1 : 0) +
            (hasBuvid3 ? 1 : 0) +
            (hasBuvid4 ? 1 : 0) +
            (hasBnut ? 1 : 0) +
            (hasUuid ? 1 : 0) +
            (hasTicket ? 1 : 0) +
            (hasBlsid ? 1 : 0) +
            (hasBuvidFp ? 1 : 0) +
            (ua ? 1 : 0),
          extraEnvs: ua
            ? [{ envName: "BILI_UA", value: ua, remarks: "哔哩哔哩自动抓取UA" }]
            : [],
          status: `SESSDATA: ✅ | bili_jct: ✅ | ${devFlags}${ua ? " | UA✅" : ""}`,
        };
      },
    },
    bilibili_app: {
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

        let accessKey = String(q.access_key || "").trim();
        let src = "query";
        if (!/^[0-9a-fA-F]{16,64}$/.test(accessKey) && authHeader) {
          const m = authHeader.match(/^(?:identify_v1|bearer)\s+([0-9a-fA-F]{16,64})$/i);
          if (m) {
            accessKey = m[1].trim();
            src = "header";
          }
        }
        if (!/^[0-9a-fA-F]{16,64}$/.test(accessKey) && metaBin.access_key) {
          if (/^[0-9a-fA-F]{16,64}$/.test(metaBin.access_key)) {
            accessKey = metaBin.access_key;
            src = "meta_bin";
          }
        }

        console.log(
          `[bilibili_app] hit ${urlNoQuery} | q=[${queryKeys.join(",")}] | h=[${headerKeys.join(",")}] | auth=${authScheme || "none"} | metaBin=${Boolean(metaBinRaw)} | matched=${accessKey ? `${src}(len=${accessKey.length})` : "no"}`
        );

        if (!/^[0-9a-fA-F]{16,64}$/.test(accessKey)) return null;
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
    },
    wps: {
      title: "WPS",
      envName: "WPS_COOKIE",
      remarks: "WPS自动抓取",
      extract(cookie, cMap) {
        const sid = getCookieCI(cMap, "wps_sid");
        if (!sid) return null;
        const hasUid = Boolean(getCookieCI(cMap, "uid"));
        const hasCsrf = Boolean(getCookieCI(cMap, "act_csrf_token") || getCookieCI(cMap, "csrf"));
        return {
          value: cookie,
          coreKey: sid,
          richness: 1 + (hasUid ? 1 : 0) + (hasCsrf ? 1 : 0),
          status: `wps_sid: ✅ | uid: ${hasUid ? "✅" : "⚠️"} | csrf: ${hasCsrf ? "✅" : "⚠️"}`,
        };
      },
    },
    macked: {
      title: "MacKed",
      envName: "MACKED_COOKIE",
      remarks: "MacKed自动抓取",
      extract(cookie, cMap) {
        let wpAuthVal = "";
        for (const k of Object.keys(cMap)) {
          if (k.toLowerCase().startsWith("wordpress_logged_in_") && cMap[k]) {
            wpAuthVal = cMap[k];
            break;
          }
        }
        if (!wpAuthVal) return null;

        let username = "";
        try {
          username = decodeURIComponent(wpAuthVal).split("|")[0].trim();
        } catch (_) {
          username = wpAuthVal.split("%7C")[0].split("|")[0].trim();
        }
        const ua = pickHeader("user-agent");
        const hasCf = Boolean(getCookieCI(cMap, "cf_clearance"));
        const entry = ua ? { cookie, ua } : { cookie };
        return {
          value: JSON.stringify([entry]),
          coreKey: wpAuthVal,
          richness: 1 + (hasCf ? 1 : 0) + (ua ? 1 : 0),
          status: username
            ? `账号: ${username} | wp_auth: ✅ | cf: ${hasCf ? "✅" : "无"}`
            : `wp_auth: ✅ | cf: ${hasCf ? "✅" : "无"}`,
        };
      },
    },
    nodeseek: {
      title: "NodeSeek",
      envName: "NS_COOKIE",
      remarks: "NodeSeek自动抓取",
      extract(cookie, cMap) {
        const sess = getCookieCI(cMap, "session");
        if (!sess) return null;
        const hasSmac = Boolean(getCookieCI(cMap, "smac"));
        const hasPjwt = Boolean(getCookieCI(cMap, "pjwt"));
        const hasCf = Boolean(getCookieCI(cMap, "cf_clearance"));
        return {
          value: stripAmpersandCookies(cookie),
          coreKey: sess,
          richness: 1 + (hasSmac ? 1 : 0) + (hasPjwt ? 1 : 0) + (hasCf ? 1 : 0),
          status: `session: ✅ | smac: ${hasSmac ? "✅" : "⚠️"} | cf: ${hasCf ? "✅" : "无"}`,
        };
      },
    },
    deepflood: {
      title: "DeepFlood",
      envName: "DF_COOKIE",
      remarks: "DeepFlood自动抓取",
      extract(cookie, cMap) {
        const sess = getCookieCI(cMap, "session");
        if (!sess) return null;
        const hasSmac = Boolean(getCookieCI(cMap, "smac"));
        const hasPjwt = Boolean(getCookieCI(cMap, "pjwt"));
        const hasCf = Boolean(getCookieCI(cMap, "cf_clearance"));
        return {
          value: stripAmpersandCookies(cookie),
          coreKey: sess,
          richness: 1 + (hasSmac ? 1 : 0) + (hasPjwt ? 1 : 0) + (hasCf ? 1 : 0),
          status: `session: ✅ | smac: ${hasSmac ? "✅" : "⚠️"} | cf: ${hasCf ? "✅" : "无"}`,
        };
      },
    },
    naixi: {
      title: "奶昔论坛",
      envName: "NAIXI_COOKIE",
      remarks: "奶昔论坛自动抓取",
      extract(cookie, cMap) {
        let authVal = "";
        let hasSaltkey = false;
        for (const k of Object.keys(cMap)) {
          if (/_auth$/i.test(k) && cMap[k]) authVal = cMap[k];
          if (/_saltkey$/i.test(k) && cMap[k]) hasSaltkey = true;
        }
        if (!authVal) return null;
        const ua = pickHeader("user-agent");
        const hasCf = Boolean(getCookieCI(cMap, "cf_clearance"));
        const entry = ua ? { cookie, ua } : { cookie };
        return {
          value: JSON.stringify([entry]),
          coreKey: authVal,
          richness: 1 + (hasSaltkey ? 1 : 0) + (hasCf ? 1 : 0) + (ua ? 1 : 0),
          status: `*_auth: ✅ | saltkey: ${hasSaltkey ? "✅" : "⚠️"} | cf: ${hasCf ? "✅" : "无"}`,
        };
      },
    },
    aliyunpan: {
      title: "阿里云盘",
      envName: "ALIYUN_REFRESH_TOKEN",
      remarks: "阿里云盘自动抓取",
      extract() {
        function decodeB64Latin1(b64) {
          const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
          const clean = String(b64 || "").replace(/[^A-Za-z0-9+/=]/g, "").replace(/=+$/, "");
          let bits = 0;
          let buf = 0;
          let out = "";
          for (let i = 0; i < clean.length; i++) {
            const idx = alphabet.indexOf(clean[i]);
            if (idx < 0) continue;
            buf = (buf << 6) | idx;
            bits += 6;
            if (bits >= 8) {
              bits -= 8;
              out += String.fromCharCode((buf >> bits) & 0xff);
            }
          }
          return out;
        }

        const respJson = hasResponse ? parseJsonSafe(respBody) : null;
        const reqJson = parseJsonSafe(body);

        let rt = String(
          (respJson && (respJson.refresh_token || respJson.refreshToken)) ||
            (reqJson && (reqJson.refresh_token || reqJson.refreshToken)) ||
            ""
        ).trim();
        let nick = String(
          (respJson && (respJson.nick_name || respJson.nickName || respJson.user_name)) || ""
        ).trim();
        let userId = String((respJson && (respJson.user_id || respJson.userId)) || "").trim();

        // 兼容网页扫码/短信登录接口 passport.(alipan|aliyundrive).com/newlogin/*.do 返回的 Base64 bizExt
        if (!rt && respJson && respJson.content && respJson.content.data && respJson.content.data.bizExt) {
          const decoded = decodeB64Latin1(respJson.content.data.bizExt);
          const biz = parseJsonSafe(decoded);
          const pds = biz && biz.pds_login_result ? biz.pds_login_result : null;
          if (pds && (pds.refreshToken || pds.refresh_token)) {
            rt = String(pds.refreshToken || pds.refresh_token).trim();
            if (!nick) nick = String(pds.nickName || pds.userName || "").trim();
            if (!userId) userId = String(pds.userId || "").trim();
          } else {
            const m = decoded.match(/"refreshToken"\s*:\s*"([A-Za-z0-9._-]{16,})"/);
            if (m && m[1]) rt = m[1].trim();
          }
        }

        if (!rt || rt.length < 16) return null;
        return {
          value: rt,
          coreKey: rt,
          accountKey: userId ? userId.toLowerCase() : "",
          remarks: nick ? `阿里云盘 - ${nick}` : "",
          richness: respJson ? 2 : 1,
          status: nick ? `账号: ${nick} | refresh_token: ✅` : "refresh_token: ✅",
        };
      },
    },
    qqmusic: {
      title: "QQ音乐",
      envName: "QQMUSIC_COOKIE",
      remarks: "QQ音乐自动抓取",
      extract(cookie, cMap) {
        const authst = getCookieCI(cMap, "qm_keyst");
        const rawUin = getCookieCI(cMap, "uin");
        const uinMatch = rawUin.match(/^o?(\d+)$/i);
        const uin = uinMatch ? uinMatch[1].replace(/^0+/, "") || uinMatch[1] : "";
        if (!authst || !uin) return null;

        let coinActId = "";
        let coinSceneId = "";
        const bodyJson = parseJsonSafe(body);
        if (bodyJson && typeof bodyJson === "object") {
          for (const item of Object.values(bodyJson)) {
            if (
              item &&
              item.module === "music.actCenter.ActCenterSignNewSvr" &&
              item.param &&
              item.param.ActID
            ) {
              if (!coinActId) coinActId = String(item.param.ActID);
              if (!coinSceneId && item.param.ScenesID) coinSceneId = String(item.param.ScenesID);
            }
          }
        }

        const prevCacheKey = `ql_qqmusic_fields_${uin}`;
        const cached = parseJsonSafe($persistentStore.read(prevCacheKey)) || {};
        const refreshKey = getCookieCI(cMap, "refresh_key") || cached.refresh_key || "";
        const loginType = getCookieCI(cMap, "tmeLoginType") || cached.login_type || "1";
        coinActId = coinActId || cached.coin_act_id || "";
        coinSceneId = coinSceneId || cached.coin_scene_id || "";

        const entry = {
          uin,
          authst,
          refresh_key: refreshKey,
          login_type: loginType,
          coin_act_id: coinActId,
          coin_scene_id: coinSceneId,
        };
        $persistentStore.write(JSON.stringify(entry), prevCacheKey);

        return {
          value: JSON.stringify([entry]),
          coreKey: `${uin}:${authst}`,
          accountKey: uin,
          richness: 1 + (refreshKey ? 2 : 0) + (coinActId ? 1 : 0),
          status: `UIN: ${uin} | refresh_key: ${refreshKey ? "✅" : "⚠️"} | 金币活动: ${coinActId ? "✅" : "默认"}`,
        };
      },
    },
    mishop: {
      title: "小米商城",
      envName: "MISHOP_COOKIE",
      remarks: "小米商城自动抓取",
      extract(cookie, cMap) {
        const token = getCookieCI(cMap, "serviceToken");
        if (!token) return null;
        const userId = getCookieCI(cMap, "userId") || getCookieCI(cMap, "cUserId") || "";
        const ua = pickHeader("user-agent");
        const dId = pickHeader("d-id");
        const dModel = pickHeader("d-model");
        const entry = { cookie };
        if (userId) entry.userId = userId;
        if (ua) entry.ua = ua;
        if (dId) entry.dId = dId;
        if (dModel) entry.dModel = dModel;
        return {
          value: JSON.stringify([entry]),
          coreKey: token,
          accountKey: userId || "",
          richness: 1 + (dId ? 1 : 0) + (ua ? 1 : 0),
          status: userId ? `UID: ${userId} | serviceToken: ✅` : "serviceToken: ✅",
        };
      },
    },
    youpin: {
      title: "小米有品",
      envName: "YOUPIN_COOKIE",
      remarks: "小米有品自动抓取",
      extract(cookie, cMap) {
        const serviceToken = getCookieCI(cMap, "serviceToken");
        if (!serviceToken) return null;
        const youpinSession = getCookieCI(cMap, "youpin_sessionid") || "";
        const distinctId = getCookieCI(cMap, "youpindistinct_id") || "";
        const ua = pickHeader("user-agent");
        const entry = { serviceToken };
        if (youpinSession) entry.youpinSession = youpinSession;
        if (distinctId) entry.distinctId = distinctId;
        if (ua) entry.ua = ua;
        return {
          value: JSON.stringify([entry]),
          coreKey: serviceToken,
          richness: 1 + (youpinSession ? 1 : 0) + (distinctId ? 1 : 0),
          status: `serviceToken: ✅ | session: ${youpinSession ? "✅" : "⚠️"}`,
        };
      },
    },
    geelygalaxy: {
      title: "吉利银河",
      envName: "GEELY_GALAXY_TOKEN",
      remarks: "吉利银河自动抓取",
      extract() {
        const qs = parseQuery(url);
        const respJson = hasResponse ? parseJsonSafe(respBody) : null;
        const respData = respJson && typeof respJson.data === "object" ? respJson.data : null;
        const dto = respData && typeof respData.centerTokenDto === "object" ? respData.centerTokenDto : null;

        const refreshToken = String(
          (dto && dto.refreshToken) ||
            (respData && respData.refreshToken) ||
            qs.refreshToken ||
            ""
        ).trim();
        const deviceSN = pickHeader("deviceSN") || pickHeader("gl_dev_id") || "";
        if (!refreshToken || !deviceSN) return null;

        const appVersion = pickHeader("appVersion") || pickHeader("gl_app_version") || "";
        const platform = pickHeader("platform") || pickHeader("gl_dev_platform") || "";
        const devModel = pickHeader("gl_dev_model") || "";
        const devBrand = pickHeader("gl_dev_brand") || "";
        const osVersion = pickHeader("gl_os_version") || "";
        const appBuild = pickHeader("gl_app_build") || "";

        const userDto = respData && typeof respData.userInfo === "object" ? respData.userInfo : respData;
        const userId = String((userDto && (userDto.userId || userDto.id || userDto.uid)) || "").trim();
        const nick = String((userDto && (userDto.nickName || userDto.nickname || userDto.userName)) || "").trim();

        const entry = { refreshToken, deviceSN };
        if (nick) entry.name = nick;
        if (appVersion) entry.appVersion = appVersion;
        if (platform) entry.platform = platform;
        if (devModel) entry.devModel = devModel;
        if (devBrand) entry.devBrand = devBrand;
        if (osVersion) entry.osVersion = osVersion;
        if (appBuild) entry.appBuild = appBuild;

        const fromResp = Boolean(dto && dto.refreshToken);
        return {
          value: JSON.stringify([entry]),
          coreKey: `${deviceSN}:${refreshToken}`,
          accountKey: userId || deviceSN,
          remarks: nick ? `吉利银河 - ${nick}` : "",
          richness: (fromResp ? 3 : 1) + (appVersion ? 1 : 0) + (platform ? 1 : 0),
          status: `deviceSN: ✅ | refreshToken: ${fromResp ? "最新响应 ✅" : "请求参数 ✅"}`,
        };
      },
    },
    geelygric: {
      title: "吉利GRIC车况",
      envName: "GEELY_GRIC_AUTH",
      remarks: "吉利GRIC车况自动抓取",
      extract() {
        const cacheKey = "ql_geelygric_merged_v1";
        const cached = parseJsonSafe($persistentStore.read(cacheKey)) || {};
        const merged = Object.assign({}, cached);

        const copyKeys = [
          "accept-language",
          "x-app-id",
          "x-app-version",
          "x-device-brand",
          "x-device-id",
          "x-device-model",
          "x-device-os-version",
          "x-platform",
          "x-sales-platform",
          "x-tenant-id",
          "x-tsp-platform",
          "x-vehicle-brand",
        ];
        for (const k of copyKeys) {
          const v = pickHeader(k);
          if (v) merged[k] = v;
        }

        const vid = pickHeader("x-vehicle-identifier");
        const vseries = pickHeader("x-vehicle-series");
        if (vid) merged["x-vehicle-identifier"] = vid;
        if (vseries) merged["x-vehicle-series"] = vseries;

        const hostMatch = url.match(/^https?:\/\/([^/?#]+)/i);
        const host = hostMatch ? hostMatch[1].toLowerCase() : "";
        if (host && host !== "gric-api.geely.com" && /\.geely\.com$/.test(host)) {
          merged.host = host;
        }

        const headerAuth = pickHeader("authorization");
        if (headerAuth) {
          merged.authorization = headerAuth;
        }

        let gotRespToken = false;
        if (hasResponse && respBody) {
          const respJson = parseJsonSafe(respBody);
          const respData = respJson && typeof respJson.data === "object" ? respJson.data : null;
          if (respData) {
            const respAccess = String(respData.accessToken || "").trim();
            const respRefresh = String(respData.refreshToken || "").trim();
            if (respAccess) {
              merged.authorization = respAccess;
              gotRespToken = true;
            }
            if (respRefresh) {
              merged.refreshToken = respRefresh;
              gotRespToken = true;
            }
          }
        }

        if (!merged.authorization) return null;
        $persistentStore.write(JSON.stringify(merged), cacheKey);

        const hasVid = Boolean(merged["x-vehicle-identifier"]);
        const hasSeries = Boolean(merged["x-vehicle-series"]);
        const hasRt = Boolean(merged.refreshToken);
        return {
          value: JSON.stringify(merged),
          coreKey: `${merged["x-tenant-id"] || ""}:${merged["x-vehicle-identifier"] || ""}:${merged.authorization}:${merged.refreshToken || ""}`,
          accountKey: merged["x-vehicle-identifier"] || merged["x-device-id"] || "",
          richness: 1 + (hasVid ? 2 : 0) + (hasSeries ? 1 : 0) + (hasRt ? 4 : 0) + (gotRespToken ? 1 : 0),
          status: `JWT: ✅ | refreshToken: ${hasRt ? "✅" : "未捕获(待重登/刷新)"} | 车辆标识: ${hasVid ? "✅" : "⚠️"}`,
        };
      },
    },
  };

  const args = parseArgs();
  const siteKey = String(args.site || "").trim().toLowerCase();
  const siteCfg = SITES[siteKey];
  if (!siteCfg) {
    $done({});
    return;
  }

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
