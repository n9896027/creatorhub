import React, { useEffect, useRef, useState } from "react";
import { Icon } from "./ui/primitives";
import { reducedMotion } from "./ui/motion";

const REGION_TEXT = { all: "全赛区", cn: "CN", en: "EN", both: "双区" };
const PLATFORM_TEXT = {
  douyin: "抖音", xhs: "小红书", rednote: "海外小红书", kuaishou: "快手",
  tiktok: "TikTok", shipinhao: "视频号", bilibili: "哔哩哔哩",
  instagram: "Instagram", twitter: "Twitter", facebook: "Facebook",
  youtube: "YouTube", wechat_mp: "微信公众号", all: "全平台",
};
const QUICK_CHIPS = [
  "盘点今日双区排期与异常",
  "挑高分线索立项并排期",
  "复盘数据给 RSI 调优建议",
  "检查全矩阵账号健康与风控",
];

const regionText = value => REGION_TEXT[value] || value || "全赛区";
const platformText = value => PLATFORM_TEXT[value] || value || "全平台";
const timeText = value => {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString(undefined, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
};
const contextText = value => {
  if (!value) return "";
  if (typeof value === "object") value = value.summary || value.description || value.note || "";
  return String(value)
    .split("\n")
    .map(line => line
      .replace(/^\s{0,3}#{1,6}\s+(.*\S)\s*#*\s*$/, "$1")
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1")
      .replace(/\*\*(.+?)\*\*/g, "$1")
      .replace(/`([^`\n]+)`/g, "$1"))
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
};
const ACTIVE_STATUS_TEXT = { in_progress: "执行中", waiting: "等待触发", planned: "已规划" };
const activeStatusText = value => ACTIVE_STATUS_TEXT[String(value || "").toLowerCase().replace(/[-\s]+/g, "_")] || String(value || "");
const choiceFor = question => {
  const options = question?.options || [];
  const recommended = question?.recommended;
  if (typeof recommended === "number") {
    if (options[recommended]) return options[recommended].label;
    if (recommended >= 1 && options[recommended - 1]) return options[recommended - 1].label;
  }
  if (typeof recommended === "string" && options.some(option => option.label === recommended)) return recommended;
  return options[0]?.label || "";
};
function DecisionContext({ value }) {
  const text = contextText(value);
  if (!text) return null;
  if (text.length <= 120) return <p className="xb-context">{text}</p>;
  return <div className="xb-ctx-wrap">
    <p className="xb-context xb-context-preview">{text}</p>
    <details className="xb-ctx-details"><summary>查看完整验收/背景说明</summary><div className="xb-context">{text}</div></details>
  </div>;
}

const errorText = detail => Array.isArray(detail)
  ? detail.map(item => `${(item.loc || []).join(".")}: ${item.msg}`).join("；")
  : typeof detail === "string" ? detail : "";

async function request(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(errorText(result.detail) || `请求失败（${response.status}）`);
  return result;
}
const get = path => request(path);
const post = (path, body = {}) => request(path, { method: "POST", body: JSON.stringify(body) });

function readPageContext(page) {
  const agent = window.CreatorHubBridge?.getAgentContext?.() || {};
  const extra = window.CreatorHubBridge?.getContext?.() || {};
  return {
    ...(page || {}),
    ...agent,
    region: agent.region || extra.region || page?.region || "all",
    tab: agent.tab || page?.tab || extra.tab || "workbench",
    platform: agent.platform || page?.platform || extra.platform || "all",
  };
}

export function AgentAssistant({ page }) {
  const pageRef = useRef(page);
  pageRef.current = page;
  const readPage = () => readPageContext(pageRef.current);

  const [open, setOpen] = useState(!!window.CreatorHubOpenAssistant);
  const [closing, setClosing] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [view, setView] = useState("hub");
  const [pageContext, setPageContext] = useState(readPage);

  const [hub, setHub] = useState(null);
  const [hubLoading, setHubLoading] = useState(false);
  const [hubError, setHubError] = useState("");
  const [notice, setNotice] = useState("");
  const [choices, setChoices] = useState({});
  const [notes, setNotes] = useState({});
  const [actionBusy, setActionBusy] = useState("");
  const [actionResult, setActionResult] = useState(null);

  const [messages, setMessages] = useState([]);
  const [activeChatId, setActiveChatId] = useState(null);
  const [waitingReply, setWaitingReply] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [sending, setSending] = useState(false);
  const [messageError, setMessageError] = useState("");

  const composed = useRef(false), mounted = useRef(true), prevOpen = useRef(open);
  const closeTimer = useRef(null), launcher = useRef(null), dialog = useRef(null);
  const title = useRef(null), scroll = useRef(null), composer = useRef(null);

  const loadHub = async () => {
    setHubLoading(true);
    setHubError("");
    try {
      const data = await get(`/api/xiaobu/hub?region=${encodeURIComponent(pageContext.region || "all")}`);
      if (!mounted.current) return;
      setHub(data);
      setChoices(previous => {
        const next = { ...previous };
        for (const item of data.needs_you_items || []) {
          (item.questions || []).forEach((question, index) => {
            const key = `${item.number}:${index}`;
            if (next[key] === undefined) next[key] = choiceFor(question);
          });
        }
        return next;
      });
    } catch (exception) {
      if (mounted.current) setHubError(exception.message);
    } finally {
      if (mounted.current) setHubLoading(false);
    }
  };

  const loadMessages = async () => {
    try {
      const data = await get("/api/xiaobu/messages?limit=40");
      if (!mounted.current) return;
      setMessages(data.messages || []);
      setActiveChatId(data.active_chat_id || null);
      setWaitingReply(!!data.waiting_reply);
      setMessageError("");
    } catch (exception) {
      if (mounted.current) setMessageError(exception.message);
    }
  };

  const refreshAll = () => {
    setNotice("");
    loadHub();
    loadMessages();
  };

  const minimize = () => {
    setOpen(false);
    requestAnimationFrame(() => launcher.current?.focus({ preventScroll: true }));
  };

  const decide = async item => {
    const answers = (item.questions || []).map((question, index) => ({
      prompt: question.prompt,
      choice: choices[`${item.number}:${index}`] || "",
    }));
    const body = { answers, note: notes[item.number] || "" };
    const expected = Number(item.version);
    if (Number.isInteger(expected)) body.expected_version = expected;
    setActionBusy(`decide:${item.number}`);
    setActionResult(null);
    try {
      await post(`/api/xiaobu/items/${item.number}/decide`, body);
      setNotice(`已拍板 Item #${item.number}，小布已收到处理指令。`);
      setNotes(previous => ({ ...previous, [item.number]: "" }));
      await loadHub();
    } catch (exception) {
      setActionResult({ key: `decide:${item.number}`, text: exception.message, tone: "error" });
    } finally {
      setActionBusy("");
    }
  };

  const runAction = async (key, operation, success) => {
    setActionBusy(key);
    setActionResult(null);
    try {
      const data = await operation();
      setActionResult({ key, text: success(data), tone: "ok" });
      await loadHub();
    } catch (exception) {
      setActionResult({ key, text: exception.message, tone: "error" });
    } finally {
      setActionBusy("");
    }
  };

  const killSwitch = paused => runAction(
    "kill-switch",
    () => post("/api/l3/system/kill-switch", { paused: !paused }),
    data => data.paused ? "已全局急停分发。" : "已恢复自动分发。",
  );

  const rsiDryRun = () => runAction(
    "rsi",
    () => post("/api/l5/rsi/cycle", { dry_run: true }),
    data => `RSI 干跑完成，策略版本 r${data.policy?.revision ?? data.cycle?.policy_revision ?? "—"}。`,
  );

  const syncInbox = () => runAction(
    "sync",
    () => post("/api/l4/ops/sync-now", {}),
    data => `已同步 ${(data.queued_accounts || []).length} 个账号的互动收件箱。`,
  );

  const approveDraft = draft => runAction(
    `approve:${draft.kind}:${draft.id}`,
    () => post(`/api/l4/ops/inbox/${draft.kind}/${draft.id}/approve`, {}),
    data => data.ok === false
      ? `已保留草稿：${data.reason || "账号仍处冷却期"}。`
      : "草稿已批准，交给现有引擎择时执行。",
  );

  const rejectDraft = draft => runAction(
    `reject:${draft.kind}:${draft.id}`,
    () => post(`/api/l4/ops/inbox/${draft.kind}/${draft.id}/reject`, { reason: "WangpoHub 决策中心驳回" }),
    () => "草稿已驳回。",
  );

  const rewriteDraft = draft => {
    const kind = draft.kind === "comment" ? "评论" : "私信";
    setView("chat");
    setPrompt(
      `请帮我改写这条${kind}草稿（${regionText(draft.region)} / ${platformText(draft.platform)}）：\n`
      + `入站内容：${draft.inbound_text || "（无）"}\n`
      + `当前草稿：${draft.draft_reply || "（空）"}\n`
      + "要求：保持平台语气与合规，控制在合适长度，保留关键信息。",
    );
    requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }));
  };

  const promoteSignal = signal => runAction(
    `promote:${signal.id}`,
    () => {
      const region = signal.region === "both"
        ? (pageContext.region === "en" ? "en" : "cn")
        : (signal.region || "cn");
      const platform = region === "en" ? "twitter" : "xhs";
      const format = (signal.suggested_formats || [])[0] || "short_text";
      return post(`/api/l1/signals/${signal.id}/promote`, {
        region,
        content_format: format,
        pillar: signal.suggested_pillar || "audit",
        title: signal.title || `情报 #${signal.id}`,
        slug: `signal-${signal.id}`,
        target_platforms: [platform],
        cross_region_adapt: false,
      });
    },
    data => `已立项为母资产 #${data.asset_id}，并生成 ${(data.variant_ids || []).length} 份派生稿。`,
  );

  const cancelJob = job => runAction(
    `cancel:${job.id}`,
    () => post(`/api/l3/dispatch/${job.id}/cancel`, { reason: "WangpoHub 决策中心撤单" }),
    () => "排期已撤销。",
  );

  const newTopic = async () => {
    setActionBusy("new-topic");
    setMessageError("");
    try {
      await post("/api/xiaobu/conversations/reset", {});
      setActiveChatId(null);
      setWaitingReply(false);
      setNotice("已新开话题，下一条消息会创建新的小布会话。");
    } catch (exception) {
      setMessageError(exception.message);
    } finally {
      setActionBusy("");
    }
  };

  const sendMessage = async event => {
    event.preventDefault();
    const text = prompt.trim();
    if (!text || sending) return;
    setSending(true);
    setMessageError("");
    setNotice("");
    try {
      const data = await post("/api/xiaobu/messages", {
        text,
        new_chat: false,
        context: {
          tab: pageContext.tab || "workbench",
          region: pageContext.region || "all",
          platform: pageContext.platform || "all",
        },
      });
      setMessages(data.messages || []);
      setActiveChatId(data.active_chat_id || null);
      setWaitingReply(!!data.waiting_reply);
      setPrompt("");
      requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }));
    } catch (exception) {
      setMessageError(exception.message);
      await loadMessages();
    } finally {
      setSending(false);
    }
  };

  useEffect(() => {
    mounted.current = true;
    window.CreatorHubOpenAssistant = false;
    const show = () => {
      setPageContext(readPage());
      setOpen(true);
    };
    const showSettings = () => {
      setPageContext(readPage());
      window.switchTab?.("settings", true);
    };
    const refreshPage = () => setPageContext(readPage());
    window.addEventListener("creatorhub:assistant:open", show);
    window.addEventListener("creatorhub:assistant:open-settings", showSettings);
    window.addEventListener("creatorhub:agent-context", refreshPage);
    return () => {
      mounted.current = false;
      window.removeEventListener("creatorhub:assistant:open", show);
      window.removeEventListener("creatorhub:assistant:open-settings", showSettings);
      window.removeEventListener("creatorhub:agent-context", refreshPage);
    };
  }, []);

  useEffect(() => {
    setPageContext(readPage());
  }, [page?.tab, page?.platform, page?.globalMode, page?.region]);

  useEffect(() => {
    if (open) loadHub();
  }, [open, pageContext.region]);

  useEffect(() => {
    if (open && view === "chat") loadMessages();
  }, [open, view]);

  useEffect(() => {
    if (!open || view !== "chat" || !waitingReply) return;
    const timer = setInterval(() => loadMessages(), 3500);
    return () => clearInterval(timer);
  }, [open, view, waitingReply]);

  useEffect(() => {
    clearTimeout(closeTimer.current);
    if (open) {
      setClosing(false);
    } else if (prevOpen.current && !reducedMotion()) {
      setClosing(true);
      closeTimer.current = setTimeout(() => setClosing(false), 195);
    } else {
      setClosing(false);
    }
    prevOpen.current = open;
    return () => clearTimeout(closeTimer.current);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    title.current?.focus({ preventScroll: true });
    const revealFocus = event => {
      const target = event.target;
      if (!dialog.current || dialog.current.contains(target) || launcher.current?.contains(target) || !target.getBoundingClientRect) return;
      const inner = target.getBoundingClientRect(), outer = dialog.current.getBoundingClientRect();
      if (inner.width && inner.height && inner.left >= outer.left && inner.right <= outer.right
        && inner.top >= outer.top && inner.bottom <= outer.bottom) setOpen(false);
    };
    document.addEventListener("focusin", revealFocus);
    return () => document.removeEventListener("focusin", revealFocus);
  }, [open]);

  useEffect(() => {
    if (view === "chat" && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [messages, view]);

  const badgeCount = hub?.badge_count || 0;
  const connected = !!hub?.orca?.connected;
  const needsYou = hub?.needs_you_items || [];
  const activeItems = hub?.active_items || [];
  const decisions = hub?.wangpo_decisions || {};
  const drafts = decisions.ops_drafts || [];
  const signals = decisions.pending_signals || [];
  const jobs = decisions.scheduled_jobs || [];
  const killPaused = !!decisions.kill_switch?.paused;

  return <div className="agent-global">
    <section id="agent-dialog" className={`agent-window agent-workspace${expanded ? " is-expanded" : ""}`} hidden={!open && !closing}
      data-state={open ? "open" : closing ? "closing" : "closed"} inert={(!open && closing) || undefined}
      role="dialog" aria-modal="false" aria-labelledby="agent-title" aria-describedby="agent-description" ref={dialog}
      onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented) { event.preventDefault(); event.stopPropagation(); minimize(); } }}>
      <div className="agent-window-header">
        <span className="agent-avatar"><Icon name="automation" /></span>
        <div className="agent-window-heading"><h2 id="agent-title" tabIndex={-1} ref={title}>小布 · 全局总助</h2><p id="agent-description">看板看全局 · 决策点按钮 · 运维交小布</p></div>
        <span className={`xb-conn${connected ? " is-on" : " is-off"}`}>{connected ? "Orca 已直连" : "Orca 未就绪"}</span>
        <button type="button" className="ghost agent-icon-button" data-spinning={hubLoading || undefined} aria-label="刷新小布数据" title="刷新决策与消息"
          onClick={refreshAll}><Icon name="refresh" /></button>
        <button type="button" className="ghost agent-icon-button agent-expand" aria-label={expanded ? "恢复浮窗大小" : "展开浮窗"} title={expanded ? "恢复浮窗大小" : "展开浮窗"}
          aria-pressed={expanded} onClick={() => setExpanded(value => !value)}><Icon name={expanded ? "overview" : "scan"} /></button>
        <button type="button" className="ghost agent-icon-button" aria-label="收起小布" title="收起（保留输入）" onClick={minimize}><Icon name="chevron" /></button>
      </div>
      <div className="agent-tabs xb-tabs" role="tablist" aria-label="小布中枢">
        <button type="button" role="tab" aria-selected={view === "hub"} data-state={view === "hub" ? "active" : "inactive"} onClick={() => setView("hub")}><Icon name="overview" />决策中心</button>
        <button type="button" role="tab" aria-selected={view === "chat"} data-state={view === "chat" ? "active" : "inactive"} onClick={() => setView("chat")}><Icon name="automation" />与小布交流</button>
      </div>
      {(hubError || messageError) && <div className="agent-error agent-banner" role="alert">{hubError || messageError}</div>}
      {notice && <div className="agent-notice agent-banner" role="status">{notice}</div>}
      <div className="agent-scroll" ref={scroll}>
        {view === "hub" && <div className="xb-hub">
          <section className="xb-section">
            <div className="agent-section-head"><h3>小布待你拍板</h3><span className="agent-status-pill">{hubLoading && !hub ? "读取中…" : `${needsYou.length} 项`}</span></div>
            {!needsYou.length && <p className="xb-empty-line">{hubLoading && !hub ? "正在读取 Orca 事项…" : "当前无待你拍板的 Orca 事项"}</p>}
            {needsYou.map(item => <article className="xb-card xb-decision" key={item.number}>
              <div className="xb-card-head"><b>#{item.number} · {item.title}</b><span className="agent-status-pill">待拍板</span></div>
              <DecisionContext value={item.context} />
              {item.error && <p className="agent-error" role="alert">{item.error}</p>}
              {(item.questions || []).map((question, index) => <div className="xb-question" key={`${item.number}-${index}`}>
                <p>{question.prompt || "请选择处理方式"}</p>
                {(question.options || []).length
                  ? <div className="xb-options">{(question.options || []).map((option, optIndex) => {
                    const selected = choices[`${item.number}:${index}`] === option.label;
                    return <button type="button" key={`${item.number}-${index}-${optIndex}`}
                    className={selected ? "xb-option is-selected" : "xb-option"} aria-pressed={selected}
                    onClick={() => setChoices(previous => ({ ...previous, [`${item.number}:${index}`]: option.label }))}>
                    <span className="xb-radio-dot" aria-hidden="true" />
                    <span className="xb-opt-copy"><b className="xb-opt-label">{option.label}</b>
                      {option.detail && <small className="xb-opt-detail">{option.detail}</small>}</span>
                    {question.recommended === optIndex && <em className="xb-rec-tag">推荐</em>}
                  </button>; })}</div>
                  : <input value={choices[`${item.number}:${index}`] || ""} maxLength={500} placeholder="填写你的选择或答复"
                    onChange={event => setChoices(previous => ({ ...previous, [`${item.number}:${index}`]: event.target.value }))} />}
              </div>)}
              <label className="xb-note">{(item.questions || []).length ? "补充说明（可选）" : "填写你的拍板意见或补充说明"}<textarea rows={2} maxLength={1000} value={notes[item.number] || ""}
                placeholder="小布会把这句话一并带到事项里"
                onChange={event => setNotes(previous => ({ ...previous, [item.number]: event.target.value }))} /></label>
              {actionResult?.key === `decide:${item.number}` && <p className={actionResult.tone === "error" ? "agent-error" : "xb-result"} role="status">{actionResult.text}</p>}
              <button type="button" className="xb-primary" disabled={actionBusy === `decide:${item.number}`}
                onClick={() => decide(item)}>{actionBusy === `decide:${item.number}` ? "正在确认并通知小布…" : "确认拍板"}</button>
            </article>)}
            <details className="xb-details"><summary>进行中 / 等待中的小布任务（{activeItems.length}）</summary>
              {activeItems.length ? <ul>{activeItems.map(item => <li key={item.number}><span>#{item.number} · {item.title}</span><small>{activeStatusText(item.status)}</small></li>)}</ul>
                : <p className="xb-muted">当前没有进行中或等待中的小布任务。</p>}
            </details>
          </section>

          <section className="xb-section">
            <div className="agent-section-head"><h3>王婆总控快捷开关</h3><span className="agent-status-pill">{killPaused ? "分发已急停" : "自动分发中"}</span></div>
            <div className="xb-actions">
              <button type="button" className="ghost" disabled={!!actionBusy} onClick={() => killSwitch(killPaused)}>
                <Icon name={killPaused ? "play" : "alert"} />{actionBusy === "kill-switch" ? "处理中…" : killPaused ? "恢复自动分发" : "全局急停分发"}</button>
              <button type="button" className="ghost" disabled={!!actionBusy} onClick={rsiDryRun}>
                <Icon name="sparkles" />{actionBusy === "rsi" ? "干跑中…" : "RSI 策略干跑评估"}</button>
              <button type="button" className="ghost" disabled={!!actionBusy} onClick={syncInbox}>
                <Icon name="refresh" />{actionBusy === "sync" ? "同步中…" : "同步互动收件箱"}</button>
            </div>
            {actionResult && ["kill-switch", "rsi", "sync"].includes(actionResult.key) && <p className={actionResult.tone === "error" ? "agent-error" : "xb-result"} role="status">{actionResult.text}</p>}
          </section>

          <section className="xb-section">
            <div className="agent-section-head"><h3>L4 互动待审草稿</h3><span className="agent-status-pill">{drafts.length} 条</span></div>
            {!drafts.length && <p className="xb-empty-line">暂无待审互动草稿。</p>}
            {drafts.map(draft => <article className="xb-card xb-draft" key={`${draft.kind}-${draft.id}`}>
              <div className="xb-card-head"><span className="xb-pill">{regionText(draft.region)}</span><span className="xb-pill">{platformText(draft.platform)}</span><small>{draft.kind === "comment" ? "评论" : "私信"} #{draft.id}</small></div>
              <p className="xb-inbound">{draft.inbound_text || draft.asset_title || "（无入站文本）"}</p>
              <blockquote>{draft.draft_reply || "（空草稿）"}</blockquote>
              <div className="xb-card-foot">
                <button type="button" className="ghost" disabled={!!actionBusy} onClick={() => approveDraft(draft)}>{actionBusy === `approve:${draft.kind}:${draft.id}` ? "批准中…" : "批准"}</button>
                <button type="button" className="ghost" disabled={!!actionBusy} onClick={() => rejectDraft(draft)}>{actionBusy === `reject:${draft.kind}:${draft.id}` ? "驳回中…" : "驳回"}</button>
                <button type="button" className="ghost" disabled={!!actionBusy} onClick={() => rewriteDraft(draft)}><Icon name="automation" />交小布改写</button>
              </div>
            </article>)}
            {actionResult && actionResult.key.startsWith("approve:") && <p className={actionResult.tone === "error" ? "agent-error" : "xb-result"} role="status">{actionResult.text}</p>}
            {actionResult && actionResult.key.startsWith("reject:") && <p className={actionResult.tone === "error" ? "agent-error" : "xb-result"} role="status">{actionResult.text}</p>}
          </section>

          <section className="xb-section">
            <div className="agent-section-head"><h3>待立项线索 &amp; 待发排期</h3></div>
            <div className="xb-split">
              <div className="xb-list-block">
                <h4>待立项线索</h4>
                {!signals.length && <p className="xb-muted">暂无待立项线索。</p>}
                {signals.map(signal => <div className="xb-row" key={signal.id}>
                  <div><b>{signal.title}</b><small>{regionText(signal.region)} · 热度 {Number(signal.heat_score || 0).toFixed(1)}</small></div>
                  <button type="button" className="ghost" disabled={!!actionBusy} onClick={() => promoteSignal(signal)}>{actionBusy === `promote:${signal.id}` ? "立项中…" : "一键立项"}</button>
                </div>)}
              </div>
              <div className="xb-list-block">
                <h4>待发排期</h4>
                {!jobs.length && <p className="xb-muted">暂无待发排期。</p>}
                {jobs.map(job => <div className="xb-row" key={job.id}>
                  <div><b>#{job.id} · {platformText(job.platform)}</b><small>{regionText(job.region)} · {timeText(job.scheduled_at)}</small></div>
                  <button type="button" className="ghost" disabled={!!actionBusy} onClick={() => cancelJob(job)}>{actionBusy === `cancel:${job.id}` ? "撤单中…" : "撤单"}</button>
                </div>)}
              </div>
            </div>
            {actionResult && (actionResult.key.startsWith("promote:") || actionResult.key.startsWith("cancel:")) && <p className={actionResult.tone === "error" ? "agent-error" : "xb-result"} role="status">{actionResult.text}</p>}
          </section>
        </div>}

        {view === "chat" && <div className="xb-chat">
          <div className="xb-chipbar">
            <div className="xb-chips">{QUICK_CHIPS.map(chip => <button type="button" key={chip} className="xb-chip" onClick={() => {
              setPrompt(chip + "\n\n");
              requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }));
            }}>{chip}</button>)}</div>
            <button type="button" className="ghost xb-new-topic" disabled={actionBusy === "new-topic"} onClick={newTopic}>
              <Icon name="plus" />{actionBusy === "new-topic" ? "新建中…" : "新开话题"}</button>
          </div>
          <div className="xb-conversation">
            {!messages.length && <div className="agent-empty"><Icon name="automation" /><p>还没有对话。问小布今天该先做什么。</p></div>}
            {messages.map(message => <div key={message.id} className={`xb-bubble${message.role === "user" ? " is-user" : " is-xiaobu"}${message.status === "failed" ? " is-failed" : ""}`}>
              <div className="xb-bubble-body">{message.content}</div>
              <div className="xb-bubble-meta"><span>{message.role === "user" ? "我" : "小布"}</span><time>{timeText(message.created_at)}</time>
                <span>{message.role === "user"
                  ? message.status === "failed" ? "发送失败" : message.status === "replied" ? "已回复" : "已送达小布 · 处理中…"
                  : "已回复"}</span></div>
            </div>)}
            {waitingReply && <div className="xb-typing"><span className="agent-running-dot" aria-hidden="true" />小布处理中…</div>}
          </div>
        </div>}
      </div>
      {view === "chat" && <div className="agent-composer-dock">
        <form onSubmit={sendMessage}>
          <label className="agent-compose-label" htmlFor="agent-prompt"><span>给小布的消息</span>
            <textarea id="agent-prompt" ref={composer} rows={2} maxLength={4000} value={prompt}
              placeholder="说清目标或直接让运维，Enter 发送…"
              onChange={event => setPrompt(event.target.value)}
              onCompositionStart={() => { composed.current = true; }}
              onCompositionEnd={() => { composed.current = false; }}
              onKeyDown={event => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing
                  && !composed.current && event.nativeEvent.keyCode !== 229) {
                  event.preventDefault();
                  if (prompt.trim() && !sending) event.currentTarget.form.requestSubmit();
                }
              }} /></label>
          <div className="agent-compose-controls">
            <span className="agent-compose-state">{sending ? "正在发送给小布…" : waitingReply ? "小布处理中，回复会自动出现在这里" : activeChatId ? "当前话题已直连小布" : "新话题 · 首条消息会创建会话"}</span>
            <button type="submit" className="agent-send-button" disabled={!prompt.trim() || sending}><Icon name="send" />{sending ? "发送中…" : "发送"}</button>
          </div>
        </form>
        <p className="agent-keyboard-help">Enter 发送 · Shift+Enter 换行 · 结论会回到这里</p>
      </div>}
      <div className="agent-window-footer"><Icon name="shield" /><span>本机直连 · 拍板与运维均经小布</span><span>{activeChatId ? "当前话题" : "新话题"}</span></div>
    </section>
    <button id="agent-launcher" type="button" ref={launcher} className="agent-launcher" aria-label={open ? "收起小布" : "打开小布"}
      aria-expanded={open} aria-haspopup="dialog" aria-controls="agent-dialog" onClick={() => open ? minimize() : (setPageContext(readPage()), setOpen(true))}>
      <Icon name="automation" /><span>{open ? "收起小布" : "小布"}</span>
      {badgeCount > 0 && <span className="xb-badge">{badgeCount} 待拍板</span>}
      {waitingReply && <span className="xb-launcher-waiting"><span className="agent-running-dot" aria-hidden="true" /><em>小布处理中…</em></span>}
    </button>
  </div>;
}
