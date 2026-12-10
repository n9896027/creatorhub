import React, { useState, useEffect, useCallback, useRef } from "react";
import { Icon } from "../ui/primitives";
import {
  PF_MAP,
  matrixApi,
  matrixToast,
  fmtCount,
  fmtShortTime,
  syncHeaderPlatformBadges,
} from "./constants";

// v0.14 指挥概览：一屏总揽。数据只来自 /api/l6/report/snapshot 与 /api/matrix/overview，
// 缺字段时显示「—」或真实零值，不补演示数据。
const REGIONS = ["cn", "en"];
const REGION_NAME = { cn: "CN 中区", en: "EN 英区" };
const PENDING_STATES = new Set(["SCHEDULED", "RETRY_WAIT", "LEASED", "SUBMITTING"]);
const ATTENTION_STATES = new Set(["FAILED", "FAILED_BUDGET", "AUTH_PAUSED", "UNCERTAIN"]);
const JOB_STATE = {
  SCHEDULED: ["待发", "info"], RETRY_WAIT: ["重试等待", "warn"], LEASED: ["派发中", "info"], SUBMITTING: ["提交中", "info"],
  SUCCEEDED: ["已发出", "ok"], FAILED: ["失败", "danger"], FAILED_BUDGET: ["预算拦截", "danger"],
  AUTH_PAUSED: ["授权暂停", "warn"], UNCERTAIN: ["待核对", "warn"],
};
// 层号与短名按后端 funnel_6layer 的真实口径命名：L3 是分发任务总数，L6 是今日已发数。
const LAYERS = [
  { id: "l1", tag: "L1", label: "线索", to: "signals" },
  { id: "l2", tag: "L2", label: "母稿", to: "vault" },
  { id: "l3", tag: "L3", label: "分发", to: "dispatch" },
  { id: "l4", tag: "L4", label: "待审", to: "ops-inbox" },
  { id: "l5", tag: "L5", label: "归因", to: "analytics" },
  { id: "l6", tag: "L6", label: "今日已发", to: "analytics" },
];
const GOAL_ROWS = [
  ["净涨粉", "followers_gained", "followers_gain_target"],
  ["阅读/播放", "impressions", "impressions_target"],
  ["有效互动", "engagements", "engagements_target"],
  ["软件购买", "conversions", "conversions_target"],
];
const GOAL_STATUS = { achieved: "已达成", in_progress: "推进中", not_started: "尚未开始" };
const CYCLE_TRIGGER = { manual: "手动", nightly: "21:00 复盘", morning: "09:30 读取", l1_dry_run: "L1 干跑" };
const FORMAT_LABEL = { short_text: "短文", long_text: "长文", image_set: "图文", short_video: "短视频", long_video: "长视频" };

const num = value => { const v = Number(value); return Number.isFinite(v) ? v : 0; };
const usd = (value, digits = 2) => `$${num(value).toFixed(digits)}`;
// 后端的无时区时间戳一律是 UTC（与 app/scheduling.py 的 utc_iso 同口径），解析时补 Z 再换算本地时间。
const stamp = value => {
  if (!value) return 0;
  let text = String(value).trim().replace(" ", "T");
  if (text.includes("T") && !/(Z|[+-]\d{2}:?\d{2})$/i.test(text)) text += "Z";
  const t = Date.parse(text);
  return Number.isFinite(t) ? t : 0;
};
const whenText = value => { const t = stamp(value); return t ? fmtShortTime(Math.floor(t / 1000)) : "—"; };
const pad = value => String(value).padStart(2, "0");
const clock = date => `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
const resolveRegion = candidate => {
  if (["all", "cn", "en"].includes(candidate)) return candidate;
  try {
    const stored = localStorage.getItem("dym-region");
    if (["all", "cn", "en"].includes(stored)) return stored;
  } catch {}
  return "all";
};

function seatState(acc, now) {
  if (acc.status !== "active") {
    return { kind: "invalid", tone: "danger", text: "需补登", title: `账号状态 ${acc.status || "未知"}，需要重新登录` };
  }
  const cooldownAt = stamp(acc.cooldown_until);
  const cooling = !!acc.cooldown_until && !(cooldownAt && cooldownAt <= now);
  if (num(acc.risk_level) > 0 || cooling) {
    const detail = [acc.last_risk_reason || "风控状态待确认", cooling ? `冷却至 ${whenText(acc.cooldown_until)}` : ""].filter(Boolean).join(" · ");
    return { kind: "risk", tone: "warn", text: cooling ? "风控冷却" : "待验证", title: detail };
  }
  if (stamp(acc.cold_start_until) > now) {
    return { kind: "ok", tone: "info", text: "冷启动", title: `冷启动保护至 ${whenText(acc.cold_start_until)}` };
  }
  return { kind: "ok", tone: "ok", text: "在线", title: "登录有效" };
}

function Pill({ tone = "mut", children, title }) {
  return <span className={`ov14-pill is-${tone}`} title={title}>{children}</span>;
}

function RegionTag({ region }) {
  const text = region === "cn" ? "CN" : region === "en" ? "EN" : "双区";
  return <span className={`ov14-rg is-${region === "cn" || region === "en" ? region : "both"}`}>{text}</span>;
}

function Platform({ id }) {
  const meta = PF_MAP[id] || { short: id || "—", name: id || "未知平台", color: "#94A3B8" };
  return (
    <span className="ov14-pf" data-pf={id || "unknown"} style={{ "--pf-c": meta.color }} title={meta.name}>
      <i aria-hidden="true" />
      <span>{meta.short}</span>
    </span>
  );
}

function Card({ area, title, tag, more, onMore, children }) {
  return (
    <section className={`ov14-card ov14-${area}`} aria-label={title}>
      <div className="ov14-card-head">
        <h3 className="ov14-title">{tag && <span className="ov14-title-tag">{tag}</span>}{title}</h3>
        {more && <button type="button" className="ov14-hit ov14-more" onClick={onMore}>{more}<span aria-hidden="true"> →</span></button>}
      </div>
      {children}
    </section>
  );
}

function StripMetric({ label, value, unit, sub, title, onClick }) {
  return (
    <button type="button" className="ov14-hit ov14-metric" onClick={onClick} title={title}>
      <span className="ov14-metric-label">{label}</span>
      <span className="ov14-metric-value">{value}{unit && <small>{unit}</small>}</span>
      <span className="ov14-metric-sub">{sub}</span>
    </button>
  );
}

function GoalBlock({ goal, region, extended }) {
  if (!goal) {
    return <div className="ov14-goal"><div className="ov14-goal-head"><b>{REGION_NAME[region]}</b><span>尚未设置活跃目标</span></div></div>;
  }
  const actual = goal.actual || {};
  const progress = goal.progress || {};
  return (
    <div className="ov14-goal" data-goal-region={region}>
      <div className="ov14-goal-head">
        <b>{REGION_NAME[region]}</b>
        <span>{num(goal.window_days) || "—"} 天窗口 · {GOAL_STATUS[goal.overall_status] || "推进中"}</span>
      </div>
      {GOAL_ROWS.map(([label, key, targetKey]) => {
        const pct = progress[key];
        const reached = pct != null && num(pct) >= 100;
        return (
          <div className="ov14-goal-row" key={key}>
            <span>{label}</span>
            <span className="ov14-goal-num">{fmtCount(actual[key])}<small> / {fmtCount(goal[targetKey])}</small></span>
            <span className="ov14-bar" aria-hidden="true"><i className={reached ? "is-done" : ""} style={{ width: `${Math.max(0, Math.min(100, num(pct)))}%` }} /></span>
            <em>{pct == null ? "未设" : `${num(pct).toFixed(num(pct) >= 100 ? 0 : 1)}%`}</em>
          </div>
        );
      })}
      {extended && (
        <div className="ov14-goal-foot">
          <span>净营收 <b>{usd(actual.net_revenue_usd)}</b><small> / {usd(goal.revenue_usd_target)}</small></span>
          <span>ROI <b>{actual.roi_ratio == null ? "—" : `${num(actual.roi_ratio).toFixed(2)}x`}</b><small>{num(goal.min_roi_target) > 0 ? ` / ${goal.min_roi_target}x` : " · 观察中"}</small></span>
        </div>
      )}
    </div>
  );
}

export function MatrixOverviewCommand({ ctx }) {
  const scope = ctx.globalMode ? "all" : ctx.platform;
  const [region, setRegion] = useState(() => resolveRegion(ctx.region));
  const [snap, setSnap] = useState(null);
  const [ov, setOv] = useState(null);
  const [snapError, setSnapError] = useState("");
  const [ovError, setOvError] = useState("");
  const [busy, setBusy] = useState(true);
  const [loadedAt, setLoadedAt] = useState(null);
  const [dry, setDry] = useState({ busy: false, note: "", error: "" });
  const [hideIdlePlatforms, setHideIdlePlatforms] = useState(() => {
    try { return localStorage.getItem("dym-hide-idle-pf") === "1"; } catch { return false; }
  });
  const requestSeq = useRef(0);
  const hideIdleRef = useRef(hideIdlePlatforms);
  hideIdleRef.current = hideIdlePlatforms;

  // 赛区联动：ctx.region 变化即时跟随；顶栏 .region-switch 点击作为兜底同步。
  useEffect(() => { setRegion(resolveRegion(ctx.region)); }, [ctx.region]);
  useEffect(() => {
    const onClick = event => {
      const button = event.target?.closest?.(".region-switch button[data-region]");
      if (!button) return;
      setTimeout(() => setRegion(resolveRegion(window.CreatorHubBridge?.getContext?.().region || button.dataset.region)), 0);
    };
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, []);

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    setBusy(true);
    const [snapshotResult, overviewResult] = await Promise.allSettled([
      matrixApi(`/api/l6/report/snapshot?window_days=7&region=${encodeURIComponent(region)}`),
      matrixApi(`/api/matrix/overview?platform=${encodeURIComponent(scope)}`),
    ]);
    // 赛区或平台已切换时丢弃迟到的旧回执，避免覆盖新范围。
    if (seq !== requestSeq.current) return;
    if (snapshotResult.status === "fulfilled") { setSnap(snapshotResult.value); setSnapError(""); }
    else setSnapError(snapshotResult.reason?.message || "读取失败");
    if (overviewResult.status === "fulfilled") {
      const res = overviewResult.value;
      setOv(res); setOvError("");
      syncHeaderPlatformBadges(res.platform_strip, hideIdleRef.current, scope);
    } else setOvError(overviewResult.reason?.message || "读取失败");
    if (snapshotResult.status === "fulfilled" || overviewResult.status === "fulfilled") setLoadedAt(new Date());
    setBusy(false);
  }, [region, scope]);

  useEffect(() => {
    load();
    const timer = setInterval(() => {
      if (!document.hidden && ctx.tab === "overview") load();
    }, 15000);
    const onRefresh = () => load();
    window.addEventListener("creatorhub:matrix:refresh", onRefresh);
    return () => {
      clearInterval(timer);
      window.removeEventListener("creatorhub:matrix:refresh", onRefresh);
    };
  }, [load, ctx.tab]);

  useEffect(() => {
    if (ov?.platform_strip) syncHeaderPlatformBadges(ov.platform_strip, hideIdlePlatforms, scope);
  }, [ov, hideIdlePlatforms, scope]);

  // 概览挂载后隐藏被替代的静态统计区
  useEffect(() => {
    const panel = document.querySelector('[data-panel="overview"]');
    if (!panel) return;
    panel.classList.add("mx-overview-enhanced");
    return () => panel.classList.remove("mx-overview-enhanced");
  }, []);

  // 概览页在桌面宽度下把页头压成单行，给一屏三行舱位让出高度（样式见 base.css 的 body.ov14-cockpit）。
  useEffect(() => {
    document.body.classList.toggle("ov14-cockpit", ctx.tab === "overview");
    return () => document.body.classList.remove("ov14-cockpit");
  }, [ctx.tab]);

  const go = tab => window.CreatorHubBridge?.navigate?.(tab, true);
  const jumpAccountFilter = filterKey => {
    window.__chAccountPresetFilter = filterKey;
    window.dispatchEvent(new CustomEvent("creatorhub:account-filter", { detail: filterKey }));
    go("accounts");
  };
  const toggleIdle = () => {
    const next = !hideIdlePlatforms;
    setHideIdlePlatforms(next);
    try { localStorage.setItem("dym-hide-idle-pf", next ? "1" : "0"); } catch {}
  };
  const dryRun = async () => {
    setDry({ busy: true, note: "", error: "" });
    try {
      await matrixApi("/api/l5/rsi/cycle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dry_run: true }) });
      setDry({ busy: false, note: `${clock(new Date())} 干跑已记录，策略未改动`, error: "" });
      matrixToast("干跑决策已记录，当前策略未改动", "ok");
      load();
    } catch (e) {
      setDry({ busy: false, note: "", error: e.message || "干跑失败" });
    }
  };

  const now = Date.now();
  const ready = !!snap;
  const dash = value => (ready ? value : "—");
  const shown = region === "all" ? REGIONS : [region];
  const stale = ready && !!snap.region && snap.region !== region;
  const pfMeta = PF_MAP[ctx.platform] || { name: ctx.platform || "当前平台" };

  // ── 账号席位 ──
  const health = snap?.accounts_health || {};
  const accounts = Array.isArray(health.items) ? health.items : [];
  const seats = accounts.map(acc => ({ acc, state: seatState(acc, now) }));
  const seatsOf = key => seats.filter(item => item.acc.region === key);
  const shownSeatCount = seats.filter(item => shown.includes(item.acc.region)).length;
  const unzoned = seats.filter(item => !REGIONS.includes(item.acc.region)).length;
  const online = key => `${num(health[key]?.active)}/${num(health[key]?.total)}`;
  const activeTotal = shown.reduce((sum, key) => sum + num(health[key]?.active), 0);
  const accountTotal = shown.reduce((sum, key) => sum + num(health[key]?.total), 0);
  const openSeat = ({ acc, state }) => {
    if (state.kind === "invalid") return jumpAccountFilter("invalid");
    if (state.kind === "risk") return go("risk-control");
    if (acc.platform && PF_MAP[acc.platform]) window.CreatorHubBridge?.selectPlatform?.(acc.platform);
    go("accounts");
  };

  // ── 漏斗、分发与 7 日指标 ──
  const funnel = Array.isArray(snap?.funnel_6layer) ? snap.funnel_6layer : [];
  const layer = (id, index) => funnel.find(item => item?.id === id) || funnel[index] || null;
  const layerCount = (id, index) => { const item = layer(id, index); return item ? item.count ?? item.value ?? 0 : null; };
  const kpis = snap?.region_kpis || {};
  const sumKpi = name => shown.reduce((sum, key) => sum + num(kpis[key]?.[name]), 0);
  const hasKpis = shown.some(key => kpis[key]);
  const pending = hasKpis ? sumKpi("pending") : num(snap?.scheduled_count);
  const succeeded = hasKpis ? sumKpi("succeeded") : num(snap?.succeeded_count);
  const attention = hasKpis ? sumKpi("attention") : num(snap?.attention_count);
  const analytics = snap?.analytics_7d || {};
  const totalsOf = key => analytics.battle_regions?.[key]?.totals || {};
  const sumTotals = name => shown.reduce((sum, key) => sum + num(totalsOf(key)[name]), 0);
  const growthRegions = snap?.growth?.by_region || {};
  const followersGained = region === "all"
    ? num(analytics.followers_gained ?? snap?.growth?.followers_gained)
    : num(growthRegions[region]?.followers_gained);
  const roi = snap?.roi_summary || {};
  const budget = snap?.budget || {};
  const l4Pending = layerCount("l4", 3) ?? num(snap?.l4_pending_count);

  // ── 阻塞告警 ──
  const alerts = ov?.alerts || {};
  const invalidCount = shown.reduce((sum, key) => sum + num(health[key]?.invalid), 0);
  const riskSeats = seats.filter(item => item.state.kind === "risk" && shown.includes(item.acc.region));
  const riskRegions = [...new Set(riskSeats.map(item => item.acc.region))];
  const riskLabel = riskSeats.some(item => item.state.text === "风控冷却") ? "风控冷却" : "风控待验";
  const blockers = [
    invalidCount > 0 && { key: "invalid", tone: "danger", label: `掉线 ${invalidCount}`, title: `${invalidCount} 个账号登录失效，点击去补登`, onClick: () => jumpAccountFilter("invalid") },
    num(alerts.proxy_issues) > 0 && { key: "proxy", tone: "danger", label: `代理异常 ${alerts.proxy_issues}`, title: "代理连接异常或指纹漂移，点击检查", onClick: () => jumpAccountFilter("proxy_issue") },
    riskSeats.length > 0 && { key: "risk", tone: "warn", label: `${riskRegions.length === 1 ? `${riskRegions[0].toUpperCase()} ` : ""}${riskLabel} ${riskSeats.length}`, title: riskSeats.map(item => `${item.acc.alias || item.acc.nickname || `#${item.acc.id}`}：${item.state.title}`).join("\n"), onClick: () => go("risk-control") },
    attention > 0 && { key: "dispatch", tone: "danger", label: `分发异常 ${attention}`, title: "失败、预算拦截、授权暂停或待核对的分发任务", onClick: () => go("dispatch") },
    num(alerts.failed_tasks) > 0 && { key: "failed", tone: "danger", label: `失败任务 ${alerts.failed_tasks}`, title: "任务队列中执行失败的任务", onClick: () => window.CreatorHubBridge?.openQueue?.("failed", ctx.globalMode) },
    num(l4Pending) > 0 && { key: "review", tone: "info", label: `待审互动 ${l4Pending}`, title: "互动草稿需人工批准后才会发送", onClick: () => go("ops-inbox") },
  ].filter(Boolean);

  // ── 分发时间轴：先排即将发出的任务，不足 6 条再补最新结果 ──
  const jobs = [...(snap?.dispatches_cn || []), ...(snap?.dispatches_en || [])];
  const upcoming = jobs.filter(job => PENDING_STATES.has(job.state)).sort((a, b) => stamp(a.scheduled_at) - stamp(b.scheduled_at) || num(a.id) - num(b.id));
  const settled = jobs.filter(job => job.state === "SUCCEEDED" || ATTENTION_STATES.has(job.state))
    .sort((a, b) => stamp(b.published_at || b.scheduled_at) - stamp(a.published_at || a.scheduled_at) || num(b.id) - num(a.id));
  const timeline = [...upcoming, ...settled].slice(0, 6);

  // ── 目标、情报、RSI、战报 ──
  const goals = snap?.goals_progress || snap?.growth?.goals_progress || [];
  const goalOf = key => goals.find(goal => goal.region === key && !goal.account_id) || goals.find(goal => goal.region === key) || null;
  const signals = (snap?.l1_top_signals || []).slice(0, 4);
  const rsi = snap?.rsi || {};
  const strategy = rsi.tomorrow_strategy;
  const brief = rsi.morning_brief;
  const lastCycle = rsi.latest_cycle;
  const series = ov?.series_7d || {};
  const days = Array.isArray(series.days) ? series.days : [];
  const seriesMax = Math.max(1, ...(series.publishes || []).map(num), ...(series.contents || []).map(num));
  const seriesEmpty = days.every((_, index) => !num(series.publishes?.[index]) && !num(series.contents?.[index]));
  const barHeight = value => `${Math.max(2, Math.round((num(value) / seriesMax) * 42))}px`;

  const systemState = !ready && snapError ? "error" : !ready ? "loading" : snap.paused ? "paused" : "running";
  const systemText = { error: "快照读取失败", loading: "正在读取真实状态", paused: "分发已急停", running: "自动分发运行中" }[systemState];
  const loadFailed = snapError || ovError;

  return (
    <div className="mx-overview ov14 wb-react-island" data-region={region} data-stale={stale ? "1" : undefined} aria-busy={busy}>
      {/* Row 1 · 全局态势与核心遥测 */}
      <div className="ov14-strip" role="region" aria-label="全局态势与核心指标">
        <div className="ov14-status">
          <span className={`ov14-sys is-${systemState}`} title={systemState === "paused" ? "急停只影响后续提交" : undefined}>
            <i aria-hidden="true" />{systemText}
          </span>
          <div className="ov14-blockers">
            {!ready ? (
              snapError ? <button type="button" className="ov14-hit ov14-chip is-danger" onClick={load} title={snapError}>重试</button> : null
            ) : blockers.length ? blockers.map(item => (
              <button key={item.key} type="button" className={`ov14-hit ov14-chip is-${item.tone}`} onClick={item.onClick} title={item.title}>{item.label}</button>
            )) : <span className="ov14-clear">全链路 0 阻塞</span>}
          </div>
        </div>
        <div className="ov14-metrics">
          <StripMetric
            label="矩阵在线" value={dash(`${activeTotal}/${accountTotal}`)} sub={shown.map(key => `${key.toUpperCase()} ${dash(online(key))}`).join(" · ")}
            title="在线账号 / 总账号 · 点击进入账号矩阵" onClick={() => go("accounts")}
          />
          <StripMetric
            label="L2 母稿 / L1 新线索" value={dash(`${fmtCount(layerCount("l2", 1))} / ${fmtCount(layerCount("l1", 0))}`)}
            sub={layer("l2", 1)?.note || "原创母稿与待立项线索"} title="点击进入内容仓库" onClick={() => go("vault")}
          />
          <StripMetric
            label="分发队列" value={dash(fmtCount(pending))} unit="待发" sub={`已成 ${dash(fmtCount(succeeded))}${attention > 0 ? ` · 异常 ${attention}` : ""}`}
            title="待发含排期、重试、派发中与提交中 · 点击进入分发队列" onClick={() => go("dispatch")}
          />
          <StripMetric
            label="7日净涨粉 / 总曝光" value={dash(`${followersGained > 0 ? "+" : ""}${fmtCount(followersGained)} / ${fmtCount(sumTotals("impressions"))}`)}
            sub={`互动 ${dash(fmtCount(sumTotals("engagements")))} · 点击 ${dash(fmtCount(sumTotals("clicks")))}`} title="点击进入数据归因与战报" onClick={() => go("analytics")}
          />
          <StripMetric
            label="7日净营收 · ROI" value={dash(usd(roi.net_revenue_usd))} unit={ready ? roi.roi_display || "0.00x" : ""}
            sub={`今日预算 ${dash(`${usd(budget.spend_today_usd, 3)} / ${usd(budget.daily_limit_usd)}`)}`} title="净营收 = 购买 − 退款 · 预算为今日 X API 花费 / 日上限" onClick={() => go("wangpo")}
          />
        </div>
        <div className="ov14-meta">
          <span className="ov14-meta-time" role={loadFailed ? "alert" : undefined} title={loadFailed ? `读取失败：${snapError || ovError}。保留上次数据。` : "最近一次成功读取时间"}>
            {loadFailed && <b>读取失败</b>}
            <span aria-label={`更新于 ${loadedAt ? clock(loadedAt) : "尚未读取"}`}>{loadedAt ? clock(loadedAt) : "—"}</span>
          </span>
          <div className="ov14-meta-actions">
            <button type="button" className="ov14-hit ov14-icon-btn" onClick={load} disabled={busy} aria-label="刷新概览" title={busy ? "读取中…" : "刷新概览"}>
              <Icon name="refresh" />
            </button>
            <button type="button" className="ov14-hit ov14-icon-btn" onClick={toggleIdle} aria-pressed={hideIdlePlatforms} aria-label={hideIdlePlatforms ? "显示全部平台" : "收纳空置平台"} title={hideIdlePlatforms ? "顶栏已收纳空置平台，点击显示全部" : "收纳顶栏空置平台"}>
              <Icon name={hideIdlePlatforms ? "eye" : "eye-off"} />
            </button>
            <button type="button" className="ov14-hit ov14-icon-btn" onClick={() => window.exportMonitorReport?.()} aria-label="导出监控报表" title="导出监控报表">
              <Icon name="download" />
            </button>
          </div>
        </div>
      </div>

      {/* Row 2 · 主作战三舱 */}
      <div className="ov14-row ov14-row-main">
        <Card area="flow" tag="L1→L6" title="六层流水线与目标达成" more="目标配置" onMore={() => go("analytics")}>
          <div className="ov14-funnel" role="group" aria-label="六层流水线">
            {LAYERS.map((def, index) => {
              const item = layer(def.id, index);
              const count = layerCount(def.id, index);
              return (
                <button key={def.id} type="button" className="ov14-hit ov14-layer" onClick={() => go(def.to)} title={item ? `${item.name || def.label} · ${item.note || ""}` : def.label}>
                  <span className="ov14-layer-tag">{def.tag}</span>
                  <b>{count == null ? "—" : fmtCount(count)}</b>
                  <span className="ov14-layer-label">{def.label}</span>
                </button>
              );
            })}
          </div>
          <div className="ov14-goals" data-count={shown.length}>
            {!ready ? <p className="ov14-empty">{snapError ? "目标读取失败" : "正在读取真实目标…"}</p>
              : shown.map(key => <GoalBlock key={key} region={key} goal={goalOf(key)} extended={shown.length === 1} />)}
          </div>
        </Card>

        <Card area="roster" title={`账号作战席位 · ${ready ? shownSeatCount : "—"}`} more="账号矩阵" onMore={() => go("accounts")}>
          {!ready ? <p className="ov14-empty">{snapError ? "账号读取失败" : "正在读取账号状态…"}</p> : (
            <div className="ov14-seats" data-cols={shown.length}>
              {shown.map(key => {
                const list = seatsOf(key);
                return (
                  <div className="ov14-seat-col" key={key}>
                    <div className="ov14-seat-head"><b>{REGION_NAME[key]} ({list.length})</b><span>{online(key)} 在线</span></div>
                    {list.length ? (
                      <div className="ov14-seat-list">
                        {list.map(item => {
                          const { acc, state } = item;
                          const name = acc.alias || acc.nickname || `账号 #${acc.id}`;
                          const handle = acc.douyin_id ? (String(acc.douyin_id).startsWith("@") ? acc.douyin_id : `@${acc.douyin_id}`) : acc.oauth_slot ? `slot ${acc.oauth_slot}` : `#${acc.id}`;
                          const focused = !ctx.globalMode && acc.platform === ctx.platform;
                          return (
                            <button key={acc.id} type="button" className={`ov14-hit ov14-seat${focused ? " is-focused" : ""}`} onClick={() => openSeat(item)} title={`${name} · ${handle} · ${state.title}`}>
                              <Platform id={acc.platform} />
                              <span className="ov14-seat-name"><b>{name}</b><small>{handle}</small></span>
                              <Pill tone={state.tone}>{state.text}</Pill>
                            </button>
                          );
                        })}
                      </div>
                    ) : <p className="ov14-empty">该赛区暂无账号</p>}
                  </div>
                );
              })}
            </div>
          )}
          {ready && unzoned > 0 && region === "all" && (
            <button type="button" className="ov14-hit ov14-note" onClick={() => go("accounts")}>另有 {unzoned} 个未分赛区账号，去账号矩阵查看 →</button>
          )}
        </Card>

        <Card area="timeline" title={region === "all" ? "双区分发排期流" : `${REGION_NAME[region]}分发排期流`} more={`全部队列 (${dash(pending)})`} onMore={() => go("dispatch")}>
          {!ready ? <p className="ov14-empty">{snapError ? "排期读取失败" : "正在读取分发排期…"}</p> : timeline.length ? (
            <div className="ov14-jobs">
              {timeline.map(job => {
                const [stateText, stateTone] = JOB_STATE[job.state] || [job.state || "未知", "mut"];
                const title = job.variant_title || job.asset_title || `任务 #${job.id}`;
                const isPending = PENDING_STATES.has(job.state);
                const when = isPending ? job.scheduled_at : job.published_at || job.scheduled_at;
                const overdue = job.state === "SCHEDULED" && stamp(job.scheduled_at) > 0 && stamp(job.scheduled_at) < now - 5 * 60 * 1000;
                return (
                  <button key={`${job.region}-${job.id}`} type="button" className="ov14-hit ov14-job" onClick={() => go("dispatch")} title={[title, job.account_name, job.last_error].filter(Boolean).join(" · ")}>
                    <span className="ov14-job-main">
                      <span className="ov14-job-title"><RegionTag region={job.region} /><Platform id={job.platform} /><b>{title}</b></span>
                      <small className={overdue ? "is-overdue" : ""}>{whenText(when)}{overdue ? " · 已过排期" : ""}{job.account_name ? ` · ${job.account_name}` : ""}</small>
                    </span>
                    <Pill tone={stateTone}>{stateText}</Pill>
                  </button>
                );
              })}
            </div>
          ) : (
            <p className="ov14-empty">当前赛区没有分发任务。<button type="button" className="ov14-hit ov14-inline" onClick={() => go("vault")}>去内容仓库派发 →</button></p>
          )}
        </Card>
      </div>

      {/* Row 3 · 情报源头、RSI 与 7 日战报 */}
      <div className="ov14-row ov14-row-base">
        <Card area="intel" tag="L1" title="高热待立项情报" more="线索池" onMore={() => go("signals")}>
          {!ready ? <p className="ov14-empty">{snapError ? "情报读取失败" : "正在读取线索…"}</p> : signals.length ? (
            <div className="ov14-signals">
              {signals.map(item => {
                const formats = (item.suggested_formats || []).map(key => FORMAT_LABEL[key] || key).slice(0, 2).join(" / ");
                return (
                  <button key={item.id} type="button" className="ov14-hit ov14-signal" onClick={() => go("signals")} title={[item.title, item.summary].filter(Boolean).join("\n")}>
                    <span className="ov14-heat">{num(item.heat_score).toFixed(1)}</span>
                    <RegionTag region={item.region} />
                    <b>{item.title}</b>
                    <small>{formats || item.suggested_pillar || item.pool_key || "待定体裁"}</small>
                  </button>
                );
              })}
            </div>
          ) : <p className="ov14-empty">当前没有待立项线索。</p>}
        </Card>

        <Card area="rsi" tag="L5" title="RSI 自进化与互动收件箱" more="RSI 详情" onMore={() => go("analytics")}>
          <div className="ov14-rsi-metrics">
            <div><span>策略</span><b>{ready ? `r${num(rsi.policy_revision)}` : "—"}</b></div>
            <div><span>熔断冷却</span><b>{dash(num(rsi.active_cooling_count))}</b></div>
            <div><span>Top 胜者</span><b>{dash(num(rsi.winner_count))}</b></div>
            <button type="button" className="ov14-hit" onClick={() => go("ops-inbox")} title="点击进入互动收件箱"><span>L4 待审</span><b>{dash(num(l4Pending))}</b></button>
          </div>
          <div className="ov14-loop" aria-label="早晚策略闭环">
            <span className={strategy ? "is-done" : ""} title={strategy ? `明日策略 ${strategy.strategy_date || ""} · r${strategy.policy_revision ?? "—"}` : "尚未生成，21:00 自动写入"}>
              <i aria-hidden="true" />{rsi.schedule?.nightly_review || "21:00"} 复盘<small>{!ready ? "—" : strategy ? `已出 ${String(strategy.strategy_date || "").slice(5)}` : "未生成"}</small>
            </span>
            <em aria-hidden="true">→</em>
            <span className={brief ? "is-done" : ""} title={brief ? `产研简报 ${brief.strategy_date || ""} · ${brief.instructions?.length || 0} 条指令` : "尚未读取，次日 09:30 自动写入"}>
              <i aria-hidden="true" />{rsi.schedule?.morning_brief || "09:30"} 简报<small>{!ready ? "—" : brief ? `已出 ${String(brief.strategy_date || "").slice(5)}` : "未生成"}</small>
            </span>
          </div>
          <p className="ov14-rsi-last">
            {!ready ? (snapError ? "周期记录读取失败" : "正在读取周期记录…") : lastCycle
              ? `最近周期：${CYCLE_TRIGGER[lastCycle.trigger_kind] || lastCycle.trigger_kind || "未知触发"} · ${lastCycle.dry_run ? "干跑" : lastCycle.status || "已执行"} · ${whenText(lastCycle.triggered_at)}`
              : "还没有 RSI 周期记录，可先干跑一次。"}
          </p>
          <div className="ov14-rsi-actions">
            <button type="button" className="ov14-hit ov14-action" onClick={dryRun} disabled={dry.busy} title="只记录决策，不改写当前策略，不外部发布">
              <Icon name="play" />{dry.busy ? "干跑评估中…" : "干跑评估"}
            </button>
            <span className={`ov14-rsi-note${dry.error ? " is-error" : ""}`} role={dry.error ? "alert" : "status"}>
              {dry.error ? `${dry.error}，策略未改动，可重试` : dry.note || (ready && rsi.available === false ? "RSI 策略尚未初始化" : "外部执行关闭 · 放大动作需人工审核")}
            </span>
          </div>
        </Card>

        <Card area="report" title={ctx.globalMode ? "7 日双区效能与产出" : `7 日双区效能 · ${pfMeta.name} 产出`} more="完整战报" onMore={() => go("analytics")}>
          <table className="ov14-cmp">
            <thead><tr><th scope="col">赛区</th><th scope="col">发帖</th><th scope="col">曝光</th><th scope="col">互动</th><th scope="col">净营收</th></tr></thead>
            <tbody>
              {REGIONS.map(key => {
                const totals = totalsOf(key);
                return (
                  <tr key={key} className={region !== "all" && region !== key ? "is-dim" : ""}>
                    <th scope="row">{REGION_NAME[key]}</th>
                    <td>{dash(fmtCount(totals.posts))}</td>
                    <td>{dash(fmtCount(totals.impressions))}</td>
                    <td>{dash(fmtCount(totals.engagements))}</td>
                    <td>{ready && growthRegions[key]?.roi_summary ? usd(growthRegions[key].roi_summary.net_revenue_usd) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="ov14-spark">
            <div className="ov14-spark-legend"><span><i className="is-pub" aria-hidden="true" />发布</span><span><i className="is-cap" aria-hidden="true" />采集作品</span></div>
            {days.length && !seriesEmpty ? (
              <div className="ov14-bars" role="img" aria-label={`近 7 日每日发布与采集作品数：${days.map((day, i) => `${day.slice(5)} 发布 ${num(series.publishes?.[i])} 采集 ${num(series.contents?.[i])}`).join("；")}`}>
                {days.map((day, index) => (
                  <div key={day} className="ov14-bar-col" title={`${day.slice(5)}：发布 ${num(series.publishes?.[index])} · 采集作品 ${num(series.contents?.[index])} · 评论 ${num(series.comments?.[index])}`}>
                    <span><i className="is-pub" style={{ height: barHeight(series.publishes?.[index]) }} /><i className="is-cap" style={{ height: barHeight(series.contents?.[index]) }} /></span>
                    <small>{day.slice(5)}</small>
                  </div>
                ))}
              </div>
            ) : <p className="ov14-empty">{ovError && !ov ? "产出趋势读取失败" : ov ? "近 7 日没有发布与采集记录" : "正在读取产出趋势…"}</p>}
          </div>
        </Card>
      </div>
    </div>
  );
}
