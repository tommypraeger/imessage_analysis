import { useEffect, useMemo, useState } from "react";
import useAnalysisForm from "state/analysisStore";
import { useShallow } from "zustand/react/shallow";
import SelectMenu from "components/common/SelectMenu";
import { getFunctionOptions } from "../functionOptions";
import Tooltip from "components/common/Tooltip";
import { postFetch } from "../../utils";
import FunctionForm from "./FunctionForms";

const FUNCTIONS_WITH_EXTRA_FORMS = new Set(["phrase", "mime_type", "message_series", "conversation_starter", "participation", "solo_conversations", "cva_plus"]);

const ScatterFormSection = () => {
  const { outputType } = useAnalysisForm(useShallow((s) => ({ outputType: s.outputType })));
  if (outputType !== "scatter") return <div />;
  return (
    <div className="input-div">
      <ScatterForm />
    </div>
  );
};

const ScatterForm = () => {
  const store = useAnalysisForm(
    useShallow((s) => ({
      scatterMode: s.scatterMode,
      setScatterMode: s.setScatterMode,
      scatterPreset: s.scatterPreset,
      setScatterPreset: s.setScatterPreset,
      scatterRegression: s.scatterRegression,
      setScatterRegression: s.setScatterRegression,
      scatterResiduals: s.scatterResiduals,
      setScatterResiduals: s.setScatterResiduals,
      scatterRroeVolume: s.scatterRroeVolume,
      setScatterRroeVolume: s.setScatterRroeVolume,
      scatterRroeAudience: s.scatterRroeAudience,
      setScatterRroeAudience: s.setScatterRroeAudience,
      scatterRroeFit: s.scatterRroeFit,
      setScatterRroeFit: s.setScatterRroeFit,
      scatterXFunction: s.scatterXFunction,
      setScatterXFunction: s.setScatterXFunction,
      scatterXCategory: s.scatterXCategory,
      setScatterXCategory: s.setScatterXCategory,
      scatterYFunction: s.scatterYFunction,
      setScatterYFunction: s.setScatterYFunction,
      scatterYCategory: s.scatterYCategory,
      setScatterYCategory: s.setScatterYCategory,
      scatterIdentity: s.scatterIdentity,
      setScatterIdentity: s.setScatterIdentity,
    }))
  );

  const functionOptions = useMemo(() => getFunctionOptions({ forScatter: true }), []);

  // Local editable text state to avoid controlled-number quirks
  const [audienceText, setAudienceText] = useState("");

  useEffect(() => {
    if (store.scatterPreset === "rroe") {
      setAudienceText(
        String(Number.isFinite(store.scatterRroeAudience) ? store.scatterRroeAudience : 1)
      );
    }
  }, [store.scatterPreset, store.scatterRroeAudience]);

  const [xCategories, setXCategories] = useState([]);
  const [yCategories, setYCategories] = useState([]);
  const renderAxisFunctionForm = (axis) => {
    const fn = axis === "x" ? store.scatterXFunction : store.scatterYFunction;
    if (!fn || !FUNCTIONS_WITH_EXTRA_FORMS.has(fn)) return null;
    const scope = axis === "x" ? "scatter-x" : "scatter-y";
    return (
      <div className="mt-2">
        <FunctionForm func={fn} scope={scope} />
      </div>
    );
  };

  // Fetch categories for a function in table mode
  const fetchCategories = (fnName, setCategories) => {
    if (!fnName) return setCategories([]);
    const args = { function: fnName, table: "" };
    postFetch("get_categories", args)
      .then((res) => {
        try {
          const cats = JSON.parse(res);
          setCategories(cats || []);
        } catch (e) {
          setCategories([]);
        }
      })
      .catch(() => setCategories([]));
  };

  useEffect(() => {
    if (store.scatterMode === "custom") fetchCategories(store.scatterXFunction, setXCategories);
  }, [store.scatterMode, store.scatterXFunction]);
  useEffect(() => {
    if (store.scatterMode === "custom") fetchCategories(store.scatterYFunction, setYCategories);
  }, [store.scatterMode, store.scatterYFunction]);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-4">
        <label className="inline-flex items-center gap-2 cursor-pointer select-none">
          <input
            className="h-4 w-4 rounded-full accent-slate-900"
            type="radio"
            name="scatter-mode"
            value="preset"
            checked={store.scatterMode === "preset"}
            onChange={() => {
              store.setScatterMode("preset");
              // Clear regression/residuals when switching to preset (presets are opinionated)
              store.setScatterRegression(false);
              store.setScatterResiduals(false);
            }}
          />
          <span className="text-sm text-slate-800">Preset</span>
        </label>
        <label className="inline-flex items-center gap-2 cursor-pointer select-none">
          <input
            className="h-4 w-4 rounded-full accent-slate-900"
            type="radio"
            name="scatter-mode"
            value="custom"
            checked={store.scatterMode === "custom"}
            onChange={() => store.setScatterMode("custom")}
          />
          <span className="text-sm text-slate-800">Custom</span>
        </label>
      </div>

      {store.scatterMode === "preset" ? (
        <div className="space-y-2">
          <h3 className="text-sm font-medium text-slate-700">Preset</h3>
          <SelectMenu
            value={store.scatterPreset}
            onChange={(val) => store.setScatterPreset(val)}
            options={[
              { value: "lfwt", label: "LFWT: Leader/Feeder vs Walker/Talker" },
              { value: "rroe", label: "RROE: Reactions Received Over Expected" },
            ]}
            placeholder="Select preset"
          />
          {store.scatterPreset === "rroe" && (
            <div className="grid grid-cols-3 gap-2 mt-2">
              <div>
                <label className="block text-xs text-slate-600 mb-1 flex items-center">
                  Volume
                  <Tooltip text={"What counts as texting volume on the x axis. Message series count a run of texts from one person once, so burst-texters and one-line texters compare fairly."} />
                </label>
                <SelectMenu
                  value={store.scatterRroeVolume}
                  onChange={(val) => store.setScatterRroeVolume(val)}
                  options={[
                    { value: "messages", label: "Messages" },
                    { value: "series", label: "Message series" },
                  ]}
                />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1 flex items-center">
                  Audience adjustment
                  <Tooltip text={"Nobody reacts to their own messages, so heavy reactors have a stingier audience. 1 fully corrects for who can react to you, 0 turns it off."} />
                </label>
                <input
                  type="number"
                  step={0.1}
                  min={0}
                  max={1}
                  value={audienceText}
                  onChange={(e) => {
                    const raw = e.target.value;
                    setAudienceText(raw);
                    const v = parseFloat(raw);
                    if (!Number.isNaN(v)) {
                      store.setScatterRroeAudience(Math.max(0, Math.min(1, v)));
                    }
                  }}
                  className="w-full border border-slate-300 rounded px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1 flex items-center">
                  Trend
                  <Tooltip text={"Shape of the expected line. A curve flattens out at high volume, so the busiest texters aren't held to an ever-lower bar."} />
                </label>
                <SelectMenu
                  value={store.scatterRroeFit}
                  onChange={(val) => store.setScatterRroeFit(val)}
                  options={[
                    { value: "linear", label: "Straight line" },
                    { value: "log", label: "Curve (log)" },
                  ]}
                />
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div>
            <h3 className="text-sm font-medium text-slate-700 mb-1">X Axis</h3>
            <div className="grid grid-cols-2 gap-2">
              <SelectMenu
                value={store.scatterXFunction}
                onChange={(val) => {
                  store.setScatterXFunction(val);
                  store.setScatterXCategory("");
                }}
                options={functionOptions.map(({ value, label, desc }) => ({ value, label, desc }))}
                placeholder="Select function"
              />
              <SelectMenu
                value={store.scatterXCategory}
                onChange={(val) => store.setScatterXCategory(val)}
                options={(xCategories || []).map((c) => ({ value: c, label: c }))}
                placeholder="Select category"
              />
            </div>
            {renderAxisFunctionForm("x")}
          </div>
          <div>
            <h3 className="text-sm font-medium text-slate-700 mb-1">Y Axis</h3>
            <div className="grid grid-cols-2 gap-2">
              <SelectMenu
                value={store.scatterYFunction}
                onChange={(val) => {
                  store.setScatterYFunction(val);
                  store.setScatterYCategory("");
                }}
                options={functionOptions.map(({ value, label, desc }) => ({ value, label, desc }))}
                placeholder="Select function"
              />
              <SelectMenu
                value={store.scatterYCategory}
                onChange={(val) => store.setScatterYCategory(val)}
                options={(yCategories || []).map((c) => ({ value: c, label: c }))}
                placeholder="Select category"
              />
            </div>
            {renderAxisFunctionForm("y")}
          </div>
        </div>
      )}

      {store.scatterMode === "custom" && (
        <div className="flex items-center gap-6 flex-wrap">
          <label className="inline-flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              className="h-4 w-4 rounded accent-slate-900"
              checked={!!store.scatterRegression}
              onChange={(e) => store.setScatterRegression(!!e.target.checked)}
            />
            <span className="text-sm text-slate-800">Add regression line</span>
          </label>
          <label className="inline-flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              className="h-4 w-4 rounded accent-slate-900"
              checked={!!store.scatterResiduals}
              onChange={(e) => store.setScatterResiduals(!!e.target.checked)}
              disabled={!store.scatterRegression}
            />
            <span className="text-sm text-slate-800">Show residuals</span>
          </label>
          <label className="inline-flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              className="h-4 w-4 rounded accent-slate-900"
              checked={!!store.scatterIdentity}
              onChange={(e) => store.setScatterIdentity(!!e.target.checked)}
            />
            <span className="text-sm text-slate-800">Add y=x line</span>
          </label>
        </div>
      )}
    </div>
  );
};

export default ScatterFormSection;
