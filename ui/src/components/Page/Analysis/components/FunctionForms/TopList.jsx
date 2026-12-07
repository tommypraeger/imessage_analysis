import useAnalysisForm from "state/analysisStore";
import { useShallow } from "zustand/react/shallow";
import SelectMenu from "components/common/SelectMenu";
import ConvoStarterForm from "./ConvoStarter";

const RANK_OPTIONS = [
  { value: "reactions", label: "Most reactions", desc: "Total reactions on the message" },
  { value: "variety", label: "Most varied", desc: "Most different kinds of reaction, ties broken by total" },
];

const TopListForm = ({ kind }) => {
  const { topN, setTopN, rankBy, setRankBy } = useAnalysisForm(
    useShallow((s) => ({
      topN: s.topN,
      setTopN: s.setTopN,
      rankBy: s.rankBy,
      setRankBy: s.setRankBy,
    }))
  );
  return (
    <div className="space-y-4">
      <div className="input-div">
        <p className="m-0 text-sm text-slate-700">How many</p>
        <div className="mt-1">
          <input
            type="number"
            min="1"
            max="100"
            step="1"
            value={topN ?? ""}
            onChange={(e) => setTopN(e.target.valueAsNumber)}
            className="border border-slate-300 rounded px-3 py-2 text-sm w-28 focus:outline-none focus:ring-2 focus:ring-slate-300"
            placeholder="e.g., 10"
          />
        </div>
      </div>
      {kind === "messages" ? (
        <div className="input-div">
          <p className="text-sm text-slate-700 mb-1">Rank by</p>
          <SelectMenu value={rankBy || "reactions"} onChange={setRankBy} options={RANK_OPTIONS} />
        </div>
      ) : (
        <ConvoStarterForm />
      )}
    </div>
  );
};

export default TopListForm;
