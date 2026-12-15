"use client";
import { PageHeader } from "@/components/ui";
import { WithIpo } from "@/components/ipo/IpoPicker";
import { Predictions } from "@/components/company/Tabs";

export default function PredictionCentre() {
  return (<div><PageHeader title="Prediction Centre" subtitle="Distributions, never a lone number. Stage A shows base rates only." />
    <WithIpo>{(id) => <Predictions id={id} />}</WithIpo></div>);
}
