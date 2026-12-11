// free signals: https://194-242-56-10.sslip.io/m/gh
import { createContext, type ReactNode, useContext, useMemo, useState } from 'react';

export type AccountCycle = 'T1' | 'T0';

interface AccountContextValue {
  account: AccountCycle;
  setAccount: (account: AccountCycle) => void;
  params: { account: AccountCycle };
  path: (url: string) => string;
}

const AccountContext = createContext<AccountContextValue | null>(null);

export function AccountProvider({ children }: { children: ReactNode }) {
  const [account, setAccount] = useState<AccountCycle>('T1');
  const value = useMemo<AccountContextValue>(() => ({
    account,
    setAccount,
    params: { account },
    path: (url) => `${url}${url.includes('?') ? '&' : '?'}account=${account}`,
  }), [account]);
  return <AccountContext.Provider value={value}>{children}</AccountContext.Provider>;
}

export function useAccount(): AccountContextValue {
  const value = useContext(AccountContext);
  if (!value) throw new Error('账户上下文尚未初始化');
  return value;
}
