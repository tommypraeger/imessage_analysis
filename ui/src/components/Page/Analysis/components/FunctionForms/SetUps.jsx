import useAnalysisForm from "state/analysisStore";
import { useShallow } from "zustand/react/shallow";
import SelectMenu from "components/common/SelectMenu";
import Tooltip from "components/common/Tooltip";

const SELF_OPTIONS = [
  {
    value: "nobody",
    label: "Nobody",
    desc: "A run of your own texts isn't a set-up: no credit when you texted right before your punchline",
  },
  {
    value: "last_other",
    label: "Last other person",
    desc: "Walk back past your own texts to the last message from someone else",
  },
];

const SetUpsForm = () => {
  const { setUpSelf, setSetUpSelf, setUpMinutes, setSetUpMinutes } = useAnalysisForm(
    useShallow((s) => ({
      setUpSelf: s.setUpSelf,
      setSetUpSelf: s.setSetUpSelf,
      setUpMinutes: s.setUpMinutes,
      setSetUpMinutes: s.setSetUpMinutes,
    }))
  );
  return (
    <div className="space-y-4">
      <div className="input-div">
        <p className="m-0 text-sm text-slate-700 flex items-center gap-2 mb-1">
          When you set yourself up
          <Tooltip text={"Who gets credit when the message right before a reacted message is from the same person."} />
        </p>
        <SelectMenu value={setUpSelf || "nobody"} onChange={setSetUpSelf} options={SELF_OPTIONS} />
      </div>
      <div className="input-div">
        <p className="m-0 text-sm text-slate-700 flex items-center gap-2">
          Set-up window (minutes)
          <Tooltip text={"The set-up must come within this many minutes of the punchline. Inline replies count up to a day later. Reactions are weighted: 😂 1, ‼️ and custom emoji 0.5, ❤️ and 👍 0.25, anything else 0."} />
        </p>
        <div className="mt-1">
          <input
            type="number"
            min="1"
            step="1"
            value={setUpMinutes ?? ""}
            onChange={(e) => setSetUpMinutes(e.target.valueAsNumber)}
            className="border border-slate-300 rounded px-3 py-2 text-sm w-28 focus:outline-none focus:ring-2 focus:ring-slate-300"
            placeholder="e.g., 10"
          />
        </div>
      </div>
    </div>
  );
};

export default SetUpsForm;
