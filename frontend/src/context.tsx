import { createContext, useContext } from "react";
import type { Programme, ProgrammeState, User } from "../api/types";

export interface AppContextValue {
  user: User;
  programmes: Programme[];
  selected: string;
  onSelect: (id: string) => void;
  state?: ProgrammeState;
  stateError: string | null;
  running: boolean;
  programme?: Programme;
}

export const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const v = useContext(AppContext);
  if (!v) throw new Error("useApp outside provider");
  return v;
}
