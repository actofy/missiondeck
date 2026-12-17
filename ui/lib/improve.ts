// One line for an analyst or improver finding. The screen shows this. It does not start a trial.

export type Finding = {
  kind: string;
  task: string;
  text?: string;
  change?: string;
  evidence_ids: string[];
  trial?: { asked?: boolean; ran?: boolean; words?: string } | null;
};

export function findingLine(finding: Finding): string {
  const what = finding.kind === "change" ? finding.change || finding.task : finding.text || finding.task;
  const count = finding.evidence_ids.length;
  const evidence = count === 1 ? "1 piece of evidence" : `${count} pieces of evidence`;
  const trial = finding.trial?.asked && !finding.trial?.ran ? " A trial waits until the improvement allowance is set." : "";
  return `${what} ${evidence}.${trial}`;
}
