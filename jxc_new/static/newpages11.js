/* Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md. */
/* ================= 老板看板 图表化(覆盖旧版) ================= */

function _dashCard(label, value, color, sub) {
  return '<div style="background:' + color + ';color:#fff;border-radius:8px;padding:16px 8px;text-align:center;overflow-wrap:anywhere">' +
    '<div style="font-size:12px;opacity:.85">' + label + '</div>' +
    '<div style="font-size:' + (String(value).length > 9 ? 18 : 23) + 'px;font-weight:bold;margin-top:6px;font-variant-numeric:tabular-nums">' + value + '</div>' +
    (sub ? '<div style="font-size:11px;opacity:.8;margin-top:2px">' + sub + '</div>' : '') + '</div>';
}
function _dashDonut(pct, label, color) {
  const pctText = jxcUI.num(pct) + '%';
  // 只限制圆弧的绘制范围，完整百分数在圆下显示，避免长小数被压缩成极小字号。
  const fill = Math.min(100, Math.max(0, pct));
  return '<div style="text-align:center;min-width:0">' +
    '<svg role="img" aria-label="' + label + '" width="110" height="110" viewBox="0 0 110 110">' +
    '<circle cx="55" cy="55" r="42" fill="none" stroke="#e3e8ee" stroke-width="12"/>' +
    '<circle cx="55" cy="55" r="42" pathLength="100" fill="none" stroke="' + color + '" stroke-width="12" ' +
    'stroke-dasharray="' + fill + ' 100" transform="rotate(-90 55 55)"/>' +
    '<text x="55" y="59" text-anchor="middle" font-size="12" fill="#475569">' + label + '</text></svg>' +
    '<div style="font-size:17px;font-weight:bold;font-variant-numeric:tabular-nums;overflow-wrap:anywhere">' + pctText + '</div></div>';
}
function _dashBars(items, color, fmt) {
  const max = Math.max.apply(null, items.map(function(x){ return x.v; }).concat([1]));
  return items.map(function(x) {
    const w = Math.max(0, x.v / max * 100);
    return '<div style="display:flex;align-items:center;margin:5px 0">' +
      '<div style="width:90px;font-size:12px;color:#555;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="' + esc(x.name) + '">' + esc(x.name) + '</div>' +
      '<div style="flex:1;background:#eef1f5;border-radius:3px;height:18px;margin:0 6px">' +
      '<div style="width:' + w + '%;background:' + color + ';height:18px;border-radius:3px"></div></div>' +
      '<div style="min-width:0;max-width:58%;overflow-wrap:anywhere;text-align:right;font-size:12px;font-weight:bold;font-variant-numeric:tabular-nums">' + (fmt || (function(v){ return v; }))(x.v) + '</div></div>';
  }).join('');
}
function _dashTrendSVG(trend) {
  const W = 680, H = 220, P = 36;
  const max = Math.max.apply(null, trend.map(function(t){ return Math.max(t.sale, t.purchase, t.expense); }).concat([1]));
  const n = trend.length;
  const step = (W - P * 2) / (n - 1 || 1);
  function pts(key) {
    return trend.map(function(t, i) {
      const x = P + i * step;
      const y = H - P - (t[key] / max) * (H - P * 2);
      return x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
  }
  let grid = '';
  for (let g = 0; g <= 4; g++) {
    const gy = P + (H - P * 2) * g / 4;
    grid += '<line x1="' + P + '" y1="' + gy + '" x2="' + (W - P) + '" y2="' + gy + '" stroke="#eef1f5"/>';
  }
  let labels = '';
  trend.forEach(function(t, i) {
    if (i % 2 === 0 || i === n - 1) labels += '<text x="' + (P + i * step) + '" y="' + (H - 12) + '" text-anchor="middle" font-size="10" fill="#888">' + esc(t.month) + '</text>';
  });
  return '<svg width="100%" viewBox="0 0 ' + W + ' ' + H + '">' + grid +
    '<polyline points="' + pts('sale') + '" fill="none" stroke="#3a6ea5" stroke-width="2.5"/>' +
    '<polyline points="' + pts('purchase') + '" fill="none" stroke="#27863f" stroke-width="2"/>' +
    '<polyline points="' + pts('expense') + '" fill="none" stroke="#c0392b" stroke-width="2"/>' +
    labels + '</svg>' +
    '<div style="text-align:center;font-size:12px"><span style="color:#3a6ea5">■ 销售</span> ' +
    '<span style="color:#27863f">■ 采购</span> <span style="color:#c0392b">■ 费用</span> <span style="color:#888">(纵轴上限 ' + jxcUI.num(max) + ')</span></div>';
}

async function dashboardPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">老板看板</b>' +
    ' <button class="btn" onclick="nav(\'dashboard\')">刷新</button>' +
    ' <button class="btn gray" id="dash_goal_btn">目标设置</button>' +
    ' <span style="font-size:12px;color:#888">数据实时统计</span>';
  const d = await api('/api/dashboard2');
  const fmt = function(v) { return (typeof v === 'number' ? jxcUI.money(v) : v); };

  // 目标设置对话框
  $('dash_goal_btn').onclick = function() {
    dlgOpen('<h3>本月目标设置</h3><div class="frm">' +
      '<label>销售目标</label><input id="g_sale" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(d.goal_sale)) + '">' +
      '<label>利润目标</label><input id="g_profit" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(d.goal_profit)) + '">' +
      '<label>采购目标</label><input id="g_purchase" type="number" step="any" value="' + jxcUI.num(jxcAmount.check(d.goal_purchase)) + '">' +
      '</div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button>' +
      '<button class="btn green" id="g_save">保存</button></div>');
    $('g_save').onclick = function() {
      api('/api/sysconfig', 'POST', { kv: { dash_goal_sale: jxcUI.num(pageDecimal('g_sale')),
        dash_goal_profit: jxcUI.num(pageDecimal('g_profit')), dash_goal_purchase: jxcUI.num(pageDecimal('g_purchase')) } })
        .then(function(){ dlgClose(); nav('dashboard'); }).catch(function(e){ alert(e.message); });
    };
  };

  // 卡片区
  const longTotal = [d.month_sale, d.today_sale, d.huikuan, d.purchase_total, d.gross, d.receivable, d.payable]
    .some(v => String(fmt(v)).length > 9);
  // 各组保持成行，窄屏按 6→3→2、4→2→1 列切换，避免末尾留下单张卡片。
  let h = `<style>
    #grid .dash-totals {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));padding:12px;gap:10px}
    #grid .dash-totals.long {grid-template-columns:repeat(3,minmax(0,1fr))}
    #grid .dash-overview {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;padding:0 12px 12px;overflow-wrap:anywhere}
    @media (max-width:820px) {
      #grid .dash-totals {grid-template-columns:repeat(3,minmax(0,1fr))}
      #grid .dash-overview {grid-template-columns:repeat(2,minmax(0,1fr))}
    }
    @media (max-width:625px) {
      #grid .dash-totals,#grid .dash-totals.long {grid-template-columns:repeat(2,minmax(0,1fr))}
    }
    @media (max-width:440px) {
      #grid .dash-overview {grid-template-columns:1fr}
    }
  </style><div class="dash-totals${longTotal ? ' long' : ''}">` +
    _dashCard('销售总额(本月)', fmt(d.month_sale), '#3a6ea5', '今日 ' + fmt(d.today_sale)) +
    _dashCard('回款总额', fmt(d.huikuan), '#16a085') +
    _dashCard('采购总额', fmt(d.purchase_total), '#27863f') +
    _dashCard('毛利总额', fmt(d.gross), '#8e44ad') +
    _dashCard('应收款', fmt(d.receivable), '#c0392b') +
    _dashCard('应付款', fmt(d.payable), '#e67e22') + '</div>';

  // 目标达成 + 毛利率/回款率 + 库存健康
  function goalBar(label, actual, goal, color) {
    const p = goal <= 0 ? 0 : actual >= goal ? 100 : jxcAmount.ratio(jxcUI.num(actual) + 'e2', goal);
    return '<div style="margin:8px 0"><div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px;font-size:12px">' +
      '<span>' + label + '</span><span>' + fmt(actual) + ' / 目标 ' + fmt(goal) + '</span></div>' +
      '<div style="background:#eef1f5;border-radius:4px;height:16px;margin-top:3px">' +
      '<div style="width:' + Math.max(0, p) + '%;background:' + color + ';height:16px;border-radius:4px"></div></div>' +
      '<div style="text-align:right;font-size:11px;color:#888">' + jxcUI.num(p) + '% / 目标 100%</div></div>';
  }
  h += '<div class="dash-overview">' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">📊 目标达成</b>' +
    goalBar('销售目标', d.month_sale, d.goal_sale || 0, '#3a6ea5') +
    goalBar('利润目标', d.month_profit, d.goal_profit || 0, '#27863f') +
    goalBar('采购目标', d.purchase_total, d.goal_purchase || 0, '#e67e22') + '</div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px;text-align:center"><b style="color:#2b528c">毛利率</b>' +
    '<div style="display:flex;justify-content:center;margin-top:8px">' + _dashDonut(d.margin_rate, '毛利/销售额', '#8e44ad') + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px;text-align:center"><b style="color:#2b528c">回款率</b>' +
    '<div style="display:flex;justify-content:center;margin-top:8px">' + _dashDonut(d.huikuan_rate, '回款/销售额', '#16a085') + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">库存健康</b>' +
    '<div style="font-size:13px;line-height:2.1;margin-top:6px">库存资金占用<br><b style="color:#3a6ea5;font-size:18px">¥' + fmt(d.stock_value) + '</b><br>' +
    '周转天数 <span style="display:inline-block;max-width:100%"><b>' + jxcUI.num(d.turnover_days) + '</b> 天</span><br>库存 SKU 数 <b>' + d.sku_count + '</b> 种<br>' +
    '缺货 SKU 数 <b style="color:#c0392b">' + (d.out_sku || 0) + '</b> 种<br>' +
    '呆滞金额 <b style="color:' + (d.stale_value > d.stock_value * 0.3 ? '#c0392b' : '#333') + '">¥' + fmt(d.stale_value) + '</b></div></div></div>';

  // 销售闭环 + 客户/供应商排行
  const loopMax = Math.max(d.loop_order, d.loop_out, d.loop_pay, 0) || 1;
  function loopBar(label, v, color) {
    // 标签与金额独立于进度条。零值不画色块，极小值也不会压缩文字。
    const w = Math.max(0, v / loopMax * 100);
    return '<div style="margin:12px 0"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px;font-size:13px;margin-bottom:5px">' +
      '<span>' + label + '</span><b style="font-variant-numeric:tabular-nums">¥' + fmt(v) + '</b></div>' +
      '<div aria-hidden="true" style="background:#eef1f5;border-radius:4px;height:10px">' +
      '<div style="background:' + color + ';border-radius:4px;height:100%;width:' + w + '%"></div></div></div>';
  }
  h += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));overflow-wrap:anywhere;gap:12px;padding:0 12px 12px">' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">销售闭环 (订单→出库→收款)</b><div style="margin-top:8px">' +
    loopBar('销售订单', d.loop_order, '#3a6ea5') + loopBar('销售出库', d.loop_out, '#27863f') + loopBar('销售收款', d.loop_pay, '#16a085') + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">客户排行</b><div style="margin-top:8px">' +
    _dashBars(d.cust_rank.map(function(x){ return { name: x.name, v: x.amount }; }), '#3a6ea5', fmt) + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">供应商排行</b><div style="margin-top:8px">' +
    _dashBars(d.supp_rank.map(function(x){ return { name: x.name, v: x.amount }; }), '#27863f', fmt) + '</div></div></div>';

  // 业务员 + 热销 + 月度趋势
  h += '<div style="display:grid;grid-template-columns:1fr 1fr 1.4fr;gap:12px;padding:0 12px 12px">' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">业务员销售排行</b><div style="margin-top:8px">' +
    _dashBars(d.staff_rank.map(function(x){ return { name: x.name, v: x.amount }; }), '#8e44ad', fmt) + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">热销商品 TOP</b><div style="margin-top:8px">' +
    _dashBars(d.hot_prod.map(function(x){ return { name: x.name, v: x.amount }; }), '#e67e22', fmt) + '</div></div>' +
    '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px"><b style="color:#2b528c">月度趋势 (近12月 销售/采购/费用)</b><div style="margin-top:8px">' +
    _dashTrendSVG(d.trend) + '</div></div></div>';

  // 低库存
  h += '<div style="padding:0 12px 12px"><div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px">' +
    '<b style="color:#2b528c">⚠ 库存预警 (≤5)</b><table style="margin-top:6px"><tr><th>编码</th><th>商品</th><th>库存</th></tr>';
  d.low_stock.forEach(function(r) {
    h += '<tr><td>' + esc(r.code) + '</td><td>' + esc(r.name) + '</td><td style="text-align:right;color:' + (r.qty <= 0 ? '#c0392b;font-weight:bold' : '#e67e22') + '">' + jxcUI.num(r.qty) + '</td></tr>';
  });
  h += '</table>' + (d.low_stock.length ? '' : '<div style="color:#27863f;padding:6px">库存充足</div>') + '</div></div>';

  grid.innerHTML = h;
  grid.style.height = '';
  grid.parentElement.style.overflow = '';
  status('数据更新于 ' + new Date().toLocaleString());
}
