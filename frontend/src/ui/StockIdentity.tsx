export default function StockIdentity({ symbol, name }: { symbol: string; name?: string | null }) {
  return (
    <span className="stock-identity">
      <strong className={name ? undefined : 'stock-name-missing'}>{name || '名称待同步'}</strong>
      <small>{symbol}</small>
    </span>
  );
}
