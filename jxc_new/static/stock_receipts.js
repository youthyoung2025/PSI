const orderReceiptNumbers = {purchase_order:/^CGD\d{11,}$/,sale_order:/^XSD\d{11,}$/,quote:/^BJ\d{11,}$/};

function conversionMatches(result, kind, body, total, id) {
  const number = kind === 'purchase' ? /^CG\d{11,}$/ : /^XS\d{11,}$/;
  if (typeof result?.billnum !== 'string' || !number.test(result.billnum) || 'num' in result ||
      !Number.isFinite(total) || result.total !== total) return false;
  // A new conversion returns just the bill number and amount. A replay also identifies its source.
  if (Object.keys(result).length === 2) return true;
  return result.replayed === true && result.request_id === id && result.kind === kind &&
    result.order_num === body.num && result.mdate === body.mdate;
}

function orderMatches(result, key, body, id) {
  if (typeof result?.num !== 'string' || !orderReceiptNumbers[key]?.test(result.num) || 'billnum' in result) return false;
  try {
    const totals = body.items.map(row => jxcAmount.line(row.qty, row.price));
    if (result.total !== jxcAmount.moneySumArray(totals)) return false;
  } catch {
    return false;
  }
  if (Object.keys(result).length === 2) return true; // Legacy direct response: num and total.
  const party = key === 'quote' ? 'customer' : 'partner';
  return result.request_id === id && result.kind === key && result.mdate === body.mdate &&
    result.wid === body.wid && result[party] === body[party] && result.keyman === (body.keyman || '') &&
    result.memo === (body.memo || '') && Array.isArray(result.items) && result.items.length === body.items.length &&
    result.items.every((row,i) => {
      const input = body.items[i];
      return row?.pid === input.pid && row.qty === input.qty && row.price === input.price;
    });
}

function countMatches(result, body, id) {
  if (typeof result?.num !== 'string' || !/^PD\d{11,}$/.test(result.num)) return false;
  if (Object.keys(result).length === 1) return true; // Legacy direct response only.
  return result.request_id === id && result.kind === 'check' &&
    result.mdate === body.mdate && result.wid === body.wid && result.memo === (body.memo || '') &&
    (result.audit === '待审核' || (result.replayed === true && result.audit === '已审核')) &&
    Array.isArray(result.items) && result.items.length === body.items.length &&
    result.items.every((row,i) => row?.pid === body.items[i].pid && row.qty === body.items[i].qty);
}

// Older servers only return a number. Never accept this as a lookup result.
function transferMatches(result, body, id) {
  if (typeof result?.num !== 'string' || !/^DB\d{11,}$/.test(result.num) || 'billnum' in result) return false;
  if (Object.keys(result).length === 1) return !body.keyman;
  return result.request_id === id && result.kind === 'transfer' &&
    (result.audit === '待审核' || result.replayed === true && result.audit === '已审核') &&
    transferContentMatches(result, body);
}

function transferContentMatches(result, body) {
  return (result.keyman ?? '') === (body.keyman ?? '') &&
    result.mdate === body.mdate && result.wid_from === body.wid_from && result.wid_to === body.wid_to &&
    result.memo === (body.memo || '') &&
    Array.isArray(result.items) && result.items.length === body.items.length &&
    result.items.every((row, i) => {
      const input = body.items[i];
      return row?.pid === input.pid && row.qty === input.qty && row.memo === (input.memo || '');
    });
}

const miscReceiptNumbers = {
  misc_in:/^QTR\d{11,}$/, misc_out:/^QTC\d{11,}$/,
  scrt:/^TL\d{11,}$/, baoyi:/^BY\d{11,}$/, baosun:/^BS\d{11,}$/,
  wailiao:/^WL\d{11,}$/, watui:/^WT\d{11,}$/, wairu:/^WR\d{11,}$/
};

const directStockLabels = {
  scrt:'生产退料', baoyi:'报溢', baosun:'报损',
  wailiao:'委外加工领料', watui:'委外加工退料', wairu:'委外加工入库'
};
const stockLabels = {transfer:'调拨', check:'盘点', ...directStockLabels};

function documentTrailMatches(rows, num, btype) {
  return rows == null || Array.isArray(rows) && rows.every(row =>
    row && typeof row === 'object' && !Array.isArray(row) &&
    (!('billnum' in row) || row.billnum === num) && (!('btype' in row) || row.btype === btype));
}

function checkMiscDetail(data, label, num, row) {
  const head = data?.head;
  const direct = Object.values(directStockLabels).includes(label);
  // Legacy read-only details may omit line numbers. Actionable rows must all match.
  if (typeof num !== 'string' || !num.trim() || head?.num !== num || head.btype !== label ||
      !Array.isArray(data.items) || (!data.items.length && label !== '盘点') || data.items.some(line =>
        !line || typeof line !== 'object' || Array.isArray(line) ||
        (direct || head.actions != null || head.expected != null || 'num' in line) && line.num !== num))
    throw new Error('原单明细不匹配，请重新查询');
  if (direct && (!matchesPostedStatus(head) || head.stock_applied !== 1 ||
      label === '生产退料' && row && 'plan_num' in row && (row.plan_num || '') !== (head.plan_num || '')))
    throw new Error('原单计划或过账状态不匹配，请重新查询');
  if (direct && !miscTotalMatches(head, data, true))
    throw new Error('原单数量或金额不匹配，请重新查询');
  if (label === '调拨' && row && 'keyman' in row && (row.keyman ?? '') !== (head.keyman ?? ''))
    throw new Error('原单经手人不匹配，请重新查询');
  if (direct || label === '调拨' || label === '盘点') {
    const fields = label === '调拨' ? ['wid', 'wid_from', 'wid_to'] : ['wid'];
    if (fields.some(k => !Number.isSafeInteger(head[k]) || head[k] <= 0 || (row?.[k] != null && row[k] !== head[k])) ||
        (label === '调拨' && (head.wid !== head.wid_from || head.wid_from === head.wid_to)))
      throw new Error('原单仓库不匹配，请重新查询');
  }
  if (!documentTrailMatches(data.logs, num, label)) throw new Error('原单流转记录不匹配，请重新查询');
}

// Older reviewed receipts omit num and audit. Posted-on-save documents always identify both.
function stockAuditMatches(result, num, expected, status, posted) {
  return result?.ok === 1 && (result.num === num || !posted && !('num' in result)) &&
    (result.audit === status || !posted && !('audit' in result)) &&
    (!('status' in result) || result.status === status) &&
    (!('stock_applied' in result) || result.stock_applied === Number(posted || status === '已审核')) &&
    (!('unchanged' in result) || result.unchanged === false) &&
    typeof result.expected === 'string' && /^[a-f0-9]{64}$/.test(result.expected) && result.expected !== expected;
}

function postedStockActions(head) {
  if (head.period_closed || head.stock_applied !== 1 || !Array.isArray(head.actions) ||
      typeof head.expected !== 'string' || !/^[a-f0-9]{64}$/.test(head.expected)) return [];
  const allowed = head.audit === '待审核' ? ['audit', 'delete'] : head.audit === '已审核' ? ['reverse'] : [];
  return allowed.filter(action => head.actions.includes(action));
}

function directStockActions(head) {
  if (head.period_closed || head.stock_applied !== 1 || head.audit !== '已审核' || !Array.isArray(head.actions) ||
      typeof head.expected !== 'string' || !/^[a-f0-9]{64}$/.test(head.expected)) return [];
  return ['edit','delete'].filter(action=>head.actions.includes(action));
}

function miscAuditLabel(head, logs) {
  // The same field holds the most recent reviewer or the person who reversed the review.
  if (!head?.auditor) return '';
  if (head.audit === '已审核') return '审核人';
  return head.audit === '待审核' && logs?.at(-1)?.action === '反审核' ? '反审人' : '';
}

function matchesPostedStatus(result) {
  return result.audit === '已审核' && (!('status' in result) || result.status === '已审核') &&
    (!('stock_applied' in result) || result.stock_applied === 1);
}

function miscMatches(result, key, body, id) {
  if (typeof result?.num !== 'string' || !miscReceiptNumbers[key]?.test(result.num) || result.ok !== 1 || 'billnum' in result) return false;
  if ('expected' in result && (typeof result.expected !== 'string' || !/^[a-f0-9]{64}$/.test(result.expected))) return false;
  if (key === 'misc_in' || key === 'misc_out') {
    if (result.audit !== '待审核' && !(result.replayed === true && result.audit === '已审核')) return false;
  } else if (!matchesPostedStatus(result)) return false;
  if (!miscTotalMatches(result, body)) return false;
  if (Object.keys(result).length === 4) return true; // Legacy: ok, num, audit, total only.
  return result.request_id === id && result.kind === key && miscContentMatches(result, key, body);
}

function miscTotalMatches(result, body, verifyLines = false) {
  // A plan return can carry a different inventory cost. Compare the entered prices only.
  try {
    const totals = body.items.map(row => jxcAmount.line(row.qty, row.price ?? 0));
    return result.total === jxcAmount.moneySumArray(totals) && (!verifyLines || body.items.every((row, i) =>
      Number.isSafeInteger(row.pid) && row.pid>0 && Number.isFinite(row.qty) && row.qty>0 &&
      Number.isFinite(row.price) && row.price>=0 && (!('total' in row) || row.total===totals[i])));
  } catch {
    return false;
  }
}

function miscContentMatches(result, key, body) {
  return result.mdate === body.mdate &&
    result.wid === body.wid && result.plan_num === (key === 'scrt' ? (body.plan_num || '').trim() : '') &&
    result.reason === (body.reason || '') && result.partner === (body.partner || body.reason || '') &&
    result.keyman === (body.keyman || '') && Array.isArray(result.items) && result.items.length === body.items.length &&
    result.items.every((row, i) => {
      const input = body.items[i];
      return row?.pid === input.pid && row.qty === input.qty && row.price === (input.price ?? 0) &&
        row.memo === (input.memo || '');
    });
}

// Desktop and mobile compare the saved lines in order. A zero input price
// means the server used the product cost at the time of creation.
function productionInMatches(result, body, id, canRead) {
  if (typeof result?.num !== 'string' || !/^SCR\d{11,}$/.test(result.num)) return false;
  if (!('request_id' in result) && !('kind' in result) && !('replayed' in result)) {
    return result.audit === '待审核'; // Direct response from an older server only.
  }
  if (result.request_id !== id || result.kind !== 'prod_in' || result.mdate !== body.mdate ||
      result.wid !== body.wid || result.plan_num !== (body.plan_num || '').trim() ||
      result.dept !== (body.dept || '').trim() || !['待审核', '已审核'].includes(result.audit)) return false;
  if (!canRead && !result.replayed && !result.items) return result.audit === '待审核';
  if (!Array.isArray(result.items) || result.items.length !== body.items.length) return false;
  const totals = [];
  try {
    for (const [i, row] of result.items.entries()) {
      const input = body.items[i];
      if (row?.pid !== input.pid || row.qty !== input.qty || !Number.isFinite(row.price) || row.price < 0 ||
          (input.price > 0 && row.price !== input.price)) return false;
      totals.push(jxcAmount.line(row.qty, row.price));
    }
    return result.total === jxcAmount.moneySumArray(totals);
  } catch {
    return false;
  }
}
