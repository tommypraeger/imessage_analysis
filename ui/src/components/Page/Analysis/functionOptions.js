// Centralized list of analysis function options
// Includes a supportsScatter flag to indicate compatibility with scatter plots

export const FUNCTION_OPTIONS = [
  { value: "top_conversations", label: "Top Conversations", desc: "The best conversations (size × spread × heat), with HTML export", supportsScatter: false, tableOnly: true },
  { value: "top_messages", label: "Top Messages", desc: "The most-reacted messages", supportsScatter: false, tableOnly: true },
  { value: "messages_sent", label: "Messages Sent", desc: "How many messages each person sends", supportsScatter: true },
  { value: "reaction", label: "Reactions Sent", desc: "How many iMessage reactions each person sends", supportsScatter: true },
  { value: "reactions_received", label: "Reactions Received", desc: "How many iMessage reactions each person receives", supportsScatter: true },
  { value: "reaction_flow", label: "Reaction Flow", desc: "Reaction send/receive matrix; pick a reaction or view all", supportsScatter: false },
  { value: "participation", label: "Participation", desc: "How often each person participates", supportsScatter: true },
  { value: "participation_correlation", label: "Participation Correlation", desc: "Pairwise participation correlation matrix (table only)", supportsScatter: false },
  { value: "conversation_starter", label: "Starters", desc: "How many times each person starts the conversation", supportsScatter: true },
  { value: "cva_plus", label: "CVA+ (Conversational Value Added)", desc: "Blended volume/efficiency score with adjustable weights", supportsScatter: true },
  { value: "set_ups", label: "Set-ups", desc: "Credit for the message right before (or replied to by) a message that gets reactions", supportsScatter: true },
  { value: "phrase", label: "Word/Phrase", desc: "How many messages include a certain word/phrase", supportsScatter: true },
  { value: "message_series", label: "Message Series", desc: "How many series of consecutive messages each person sends", supportsScatter: true },
  { value: "solo_conversations", label: "Solo Conversations", desc: "How often a member starts a conversation that no one joins", supportsScatter: true },
  { value: "word_count", label: "Word Count", desc: "Average word count per message", supportsScatter: true },
  { value: "word_length", label: "Word Length", desc: "Average length of each word sent", supportsScatter: true },
  { value: "attachment", label: "Attachments", desc: "How many messages are attachments", supportsScatter: true },
  { value: "link", label: "Links", desc: "How many messages are links", supportsScatter: true },
  { value: "emoji", label: "Emoji", desc: "How many messages include emoji", supportsScatter: true },
  { value: "game", label: "Games", desc: "How many messages are iMessage games", supportsScatter: true },
  { value: "tweet", label: "Tweets", desc: "How many messages are tweets", supportsScatter: true },
  { value: "all_caps", label: "All Caps", desc: "How many messages are in all caps", supportsScatter: true },
  { value: "mime_type", label: "File Type", desc: "How many messages are of a specific file type", supportsScatter: true },
];

export const isTableOnly = (func) =>
  func === "reaction_flow" || FUNCTION_OPTIONS.some((o) => o.value === func && o.tableOnly);

export const getFunctionOptions = (opts = {}) => {
  const { forScatter = false } = opts;
  if (!forScatter) return FUNCTION_OPTIONS;
  return FUNCTION_OPTIONS.filter((o) => o.supportsScatter);
};
