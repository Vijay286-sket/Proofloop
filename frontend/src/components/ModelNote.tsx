"use client";

import React from "react";
import { Note } from "@/components/ui";
import { useApi } from "@/lib/data";

export interface ModelStatus {
  configured: boolean;
  model: string | null;
  embedding_model: string | null;
}

export const useModel = () => useApi<ModelStatus>("/intelligence/status");

export function ModelNote() {
  const status = useModel();
  if (status.data?.configured !== false) return null;
  return (
    <Note tone="warn">
      No model is connected, so model-assisted features are off. The person who runs your ProofLoop
      server can set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL.
    </Note>
  );
}
