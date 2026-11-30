import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import { createSearchParams, useNavigate, useSearchParams, type SetURLSearchParams } from 'react-router-dom';

const WorkspaceNavigationContext = createContext<{
  params: URLSearchParams;
  setParams: SetURLSearchParams;
  open: (path: string) => boolean;
} | null>(null);

export function WorkspaceNavigation({ search, open, children }: {
  search?: string; open: (path: string) => boolean; children: ReactNode;
}) {
  const [params, setLocalParams] = useState(() => createSearchParams(search));
  const setParams = useCallback<SetURLSearchParams>((next) => {
    setLocalParams(previous => createSearchParams(typeof next === 'function' ? next(previous) : next));
  }, []);
  const value = useMemo(() => ({ params, setParams, open }), [params, setParams, open]);
  return <WorkspaceNavigationContext.Provider value={value}>{children}</WorkspaceNavigationContext.Provider>;
}

export function useWorkspaceParams(): [URLSearchParams, SetURLSearchParams] {
  const navigation = useContext(WorkspaceNavigationContext);
  const standalone = useSearchParams();
  return navigation ? [navigation.params, navigation.setParams] : standalone;
}

export function useWorkspaceOpen() {
  const navigation = useContext(WorkspaceNavigationContext);
  const navigate = useNavigate();
  return (path: string) => {
    if (!navigation?.open(path)) navigate(path);
  };
}
