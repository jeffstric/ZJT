import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');

function createVendorLabelHelpers() {
    const start = source.indexOf('const VENDOR_SHORT_LABELS = {');
    const end = source.indexOf('let llmModelCatalog', start);
    const slice = source.slice(start, end);
    return new Function(`${slice}; return { VENDOR_SHORT_LABELS, getVendorShortLabel };`)();
}

describe('script_writer 模型选择器供应商短名', () => {
    it('中国移动显示为「移动」短名，而非原始 vendor_name', () => {
        const { getVendorShortLabel } = createVendorLabelHelpers();
        expect(getVendorShortLabel('china_mobile')).toBe('移动');
        expect(getVendorShortLabel('CHINA_MOBILE')).toBe('移动');
    });

    it('短名映射的键均为小写且值非空（查找时会先把 vendor_name 转小写）', () => {
        const { VENDOR_SHORT_LABELS } = createVendorLabelHelpers();
        for (const [vendorName, label] of Object.entries(VENDOR_SHORT_LABELS)) {
            expect(vendorName, vendorName).toBe(vendorName.toLowerCase());
            expect(String(label).trim(), vendorName).not.toBe('');
        }
    });

    it('未知供应商回退 vendor_name 原文', () => {
        const { getVendorShortLabel } = createVendorLabelHelpers();
        expect(getVendorShortLabel('unknown_vendor')).toBe('unknown_vendor');
        expect(getVendorShortLabel('')).toBe('');
        expect(getVendorShortLabel(undefined)).toBe('');
    });
});
