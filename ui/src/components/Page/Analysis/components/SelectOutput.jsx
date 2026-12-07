import { useEffect } from "react";
import useAnalysisForm from "state/analysisStore";
import { useShallow } from "zustand/react/shallow";
import useAnalysisRunner from "../useAnalysisRunner";
import SelectMenu from "components/common/SelectMenu";
import { isTableOnly } from "../functionOptions";

const SelectOutput = () => {
  const { outputType, setOutputType, func, graphIndividual } = useAnalysisForm(
    useShallow((s) => ({
      outputType: s.outputType,
      setOutputType: s.setOutputType,
      func: s.func,
      graphIndividual: s.graphIndividual,
    }))
  );
  const { fetchCategories } = useAnalysisRunner();

  const graphDisabled = isTableOnly(func);

  // Table-only analyses (e.g. reaction_flow, top lists) switch graph back to table
  useEffect(() => {
    if (graphDisabled && outputType === "graph") {
      setOutputType("table");
    }
  }, [graphDisabled]);

  return (
    <>
    <h2 className="text-sm font-medium text-slate-700 mb-1">Output Type</h2>
    <SelectMenu
      value={outputType}
      onChange={(val) => {
        if (val === "graph" && graphDisabled) return;
        setOutputType(val);
        if (func !== "" && (val === "table" || val === "graph")) {
          fetchCategories(func, val, graphIndividual);
        }
      }}
      options={[
        { value: "table", label: "Table" },
        { value: "graph", label: "Line Graph", disabled: graphDisabled },
        { value: "scatter", label: "Scatter Plot" },
      ]}
      placeholder="Select output"
    />
    </>
  );
};

export default SelectOutput;
