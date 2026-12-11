// free signals: https://194-242-56-10.sslip.io/m/gh
import type { TablePaginationConfig } from 'antd/es/table';

export const DEFAULT_PAGE_SIZE = 20;
export const PAGE_SIZE_OPTIONS = [20, 50, 100];

export function tablePagination(total: number): TablePaginationConfig {
  return {
    defaultPageSize: DEFAULT_PAGE_SIZE,
    pageSizeOptions: PAGE_SIZE_OPTIONS,
    showSizeChanger: true,
    showTotal: (count, range) => `第 ${range[0]}–${range[1]} 条 · 共 ${count} 条`,
    position: ['bottomRight'],
    locale: { items_per_page: '条 / 页' },
    total,
  };
}
