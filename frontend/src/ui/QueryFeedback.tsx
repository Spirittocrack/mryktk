// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import { Alert, Button } from 'antd';

export default function QueryFeedback({ error, retry, cached = false }: {
  error: boolean; retry: () => unknown; cached?: boolean;
}) {
  if (!error) return null;
  return <Alert className="query-feedback" type="error" showIcon
    message={cached ? '更新失败，当前展示上次成功获取的数据' : '暂时无法获取数据'}
    description="请重试以获取最新状态。"
    action={<Button size="small" onClick={() => void retry()}>重试</Button>} />;
}
