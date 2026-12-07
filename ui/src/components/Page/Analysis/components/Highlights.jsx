import { useState } from "react";
import { exportConversation } from "../utils";

const formatWhen = (time, withYear = true) => {
  const d = new Date(time.replace(" ", "T"));
  if (Number.isNaN(d.getTime())) return time;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    ...(withYear ? { year: "numeric" } : {}),
    hour: "numeric",
    minute: "2-digit",
  });
};

const formatClock = (time) => {
  const d = new Date(time.replace(" ", "T"));
  return Number.isNaN(d.getTime())
    ? time
    : d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
};

const ATTACHMENT_LABELS = { image: "📷 a photo", video: "🎥 a video", audio: "🎙 a voice memo" };

const Reactions = ({ reactions }) =>
  reactions && reactions.length > 0 ? (
    <span className="inline-flex flex-wrap gap-1">
      {reactions.map((r) => (
        <span key={r.type} title={r.type} className="text-xs bg-slate-100 rounded-full px-2 py-0.5">
          {r.emoji} {r.count}
        </span>
      ))}
    </span>
  ) : null;

const MessageText = ({ message, clamp = false }) => {
  if (!message) return null;
  const kind = (message.type || "").split("/")[0];
  const text = message.text || (message.hasAttachment ? ATTACHMENT_LABELS[kind] || "📎 an attachment" : "");
  return <p className={`m-0 whitespace-pre-wrap break-words ${clamp ? "line-clamp-3" : ""}`}>{text}</p>;
};

const ExportButton = ({ conversation }) => {
  const [state, setState] = useState("idle"); // idle | working | error
  const onClick = () => {
    setState("working");
    exportConversation({
      start: conversation.start,
      end: conversation.end,
      title: `#${conversation.rank} conversation · ${formatWhen(conversation.start)}`,
    })
      .then((response) => {
        if (response && response.errorMessage) {
          alert(response.errorMessage);
          setState("error");
        } else {
          setState("idle");
        }
      })
      .catch(() => setState("error"));
  };
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={state === "working"}
      className="shrink-0 text-xs px-3 py-1.5 rounded border border-slate-300 hover:border-slate-400 bg-white disabled:text-slate-400"
      title="Open this conversation as an HTML page with photos and videos embedded"
    >
      {state === "working" ? "Exporting…" : "Export HTML"}
    </button>
  );
};

const ConversationCard = ({ c }) => (
  <li className="border border-slate-200 rounded p-4 bg-white">
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <div className="text-sm font-medium">
          #{c.rank} · {formatWhen(c.start)} – {formatClock(c.end)}
        </div>
        <div className="text-xs text-slate-600 mt-0.5">
          Started by {c.starter} · {c.messages} messages · {c.reactions} reactions · score {c.score}
        </div>
        <div className="text-xs text-slate-500 mt-0.5">{c.participants.join(", ")}</div>
      </div>
      <ExportButton conversation={c} />
    </div>
    {c.opener && (
      <div className="mt-3 text-sm">
        <span className="text-xs text-slate-500">Opener · {c.opener.sender}</span>
        <MessageText message={c.opener} clamp />
      </div>
    )}
    {c.bestMessage && c.bestMessage.guid !== (c.opener && c.opener.guid) && (
      <div className="mt-2 text-sm">
        <span className="text-xs text-slate-500">
          Most reacted · {c.bestMessage.sender} <Reactions reactions={c.bestMessage.reactions} />
        </span>
        <MessageText message={c.bestMessage} clamp />
      </div>
    )}
  </li>
);

const MessageCard = ({ m }) => (
  <li className="border border-slate-200 rounded p-4 bg-white flex gap-4">
    {m.thumbnail && (
      <img src={m.thumbnail} alt="" className="w-24 h-24 object-cover rounded shrink-0" />
    )}
    <div className="min-w-0 text-sm">
      <div className="text-xs text-slate-600 mb-1 flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-900">#{m.rank} · {m.sender}</span>
        <span>{formatWhen(m.time)}</span>
        <Reactions reactions={m.reactions} />
      </div>
      <MessageText message={m} />
    </div>
  </li>
);

const Highlights = ({ data }) => {
  const { kind, items = [] } = data || {};
  if (items.length === 0) {
    return <p className="text-center text-slate-500 text-sm">Nothing to show for these inputs.</p>;
  }
  return (
    <ol className="space-y-3 list-none p-0 m-0">
      {kind === "conversations"
        ? items.map((c) => <ConversationCard key={c.start} c={c} />)
        : items.map((m) => <MessageCard key={m.guid || m.time} m={m} />)}
    </ol>
  );
};

export default Highlights;
