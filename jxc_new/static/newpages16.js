/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次2: 杂项单据 易特式开单引擎(覆盖旧miscPage) + 订单开单页 ================= */

const BE_MISC_CFG = {
  misc_in:   ['其它入库单', '其它入库', 1],
  misc_out:  ['其它出库单', '其它出库', -1],
  baoyi:     ['库存报溢单', '报溢', 1],
  baosun:    ['库存报损单', '报损', -1],
  scrt:      ['生产退料单', '生产退料', 1],
  wailiao:   ['委外加工领料单', '委外加工领料', -1],
  watui:     ['委外加工退料单', '委外加工退料', 1],
  wairu:     ['委外加工入库单', '委外加工入库', 1]
};

const editableDirectQueries = {scrt:'q_sc_ret', wailiao:'q_ww_ling', watui:'q_ww_tui', wairu:'q_ww_in'};

window.editMisc = function(btype, num, expected){ window.__MISC_EDIT__ = { btype, num, expected }; nav(btype); };

async function miscPage(btype, bar, grid) {
  const info = BE_MISC_CFG[btype] || MISC_TYPES[btype];
  if (!WAREHOUSES.length) await loadWarehouses();
  const today = jxcUI.today();
  const MISC_STATE = { btype: btype, items: [], num: '', editMode: false, partner: '' };
  const planField = btype === 'scrt' ? await materialPlanField('ms_plan') : '';
  window.MISC_ITEMS = MISC_STATE.items;

  const editable = !!editableDirectQueries[btype];
  const query = editableDirectQueries[btype] || {misc_in:'q_qt_in',misc_out:'q_qt_out',baoyi:'r2_baoyi',baosun:'r2_baosun'}[btype];
  const audit = ['misc_in','misc_out'].includes(btype);
  const postedMisc = !!miscReceiptNumbers[btype];
  const directMisc = directStockLabels[btype] ? btype : null;
  const byReason = ['scrt','baoyi','baosun'].includes(btype);
  const tools = entryForms.toolbar(bar,grid,{prefix:'ms',title:info[0],query,path:'/api/misc/'+btype+'/',audit,postedMisc,editable,
    directMisc,
    onReadback: restoreItems,
    async onStockChange() {
      await hints.reload();
      if (!tools.active()) return;
      msRender();
    }});

  grid.innerHTML =
    '<div style="background:#fffbe6;border:1px solid #e8d48a;border-radius:4px;padding:10px 14px;margin-bottom:8px;display:flex;align-items:center;gap:14px">' +
    '<b style="font-size:20px;color:#2b528c">' + info[0] + '</b>' +
    '<label style="font-size:13px">日期</label><input id="be_mdate" type="date" value="' + today + '" style="width:120px">' +
    '<label style="font-size:13px">单据编号</label><input id="be_num" readonly placeholder="保存时生成" style="width:140px;background:#f4f6f9">' +
    '</div>' +
    '<div style="display:grid;grid-template-columns:110px 1fr 110px 1fr 110px 1fr;gap:7px 8px;background:#f4f6f9;padding:10px;border-radius:4px;margin-bottom:8px;font-size:13px">' +
    '<label style="text-align:right;color:#555">' + (info[2] < 0 ? '出库仓库' : '入库仓库') + '</label><select id="be_wid"></select>' +
    planField +
    '<label style="text-align:right;color:#555">' + (byReason ? '业务原因' : info[2] < 0 ? '发往单位' : '来源单位') + '</label><input id="be_reason" placeholder="' + (byReason ? '选填' : directMisc ? '加工厂' : info[2] < 0 ? '如: 破损/丢失/委外厂' : '如: 盘盈/赠品') + '" style="width:180px">' +
    '<label style="text-align:right;color:#555">经手人 <span style="color:#c0392b">*</span></label><input id="be_keyman" value="' + esc(ME ? ME.realname : '') + '">' +
    '<label style="text-align:right;color:#555">制单</label><input id="ms_operator" readonly value="' + esc(ME ? ME.realname : '') + '">' +
    '</div>' +
    entryForms.detail('ms');
  tools.bindWarehouses('be_wid');

  const [products, st] = await Promise.all([apiGet('/api/products?for_bill=1'), billStockRows()]);
  if (!tools.active()) return;
  const hints = bindBillProductHints(products, 'be_wid', st);

  $('be_quick').addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    const kw = $('be_quick').value.trim();
    if (!kw) return;
    const qty = pageDecimal('be_qty', 1);
    const hits = billProductMatches(products,kw);
    if (hits.length === 1) { msAddItem(hits[0], qty); $('be_quick').value = ''; $('be_quick').focus(); }
    else if (hits.length > 1) { msPick(hits, qty); $('be_quick').value = ''; }
    else { alert('未找到产品: ' + kw); }
  });
  $('be_addq').onclick = function() { $('be_quick').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); };
  $('be_pick').onclick = function(){ msPick(products, 1); };
  $('ms_save').onclick = function() { msSave(); };

  msRender();
  $('be_wid').addEventListener('change', msRender);

  const editInfo = window.__MISC_EDIT__ || null;
  window.__MISC_EDIT__ = null;
  if (editInfo && editInfo.btype === btype) {
    MISC_STATE.editMode = true; MISC_STATE.num = editInfo.num;
    tools.setDocument(editInfo.num,'载入中',[]);
    await tools.run(async () => {
      const d = await apiGet('/api/misc/' + btype + '/' + encodeURIComponent(editInfo.num));
      if (!tools.active()) return;
      const h = d.head || d;
      if (directMisc) {
        checkMiscDetail(d,info[1],editInfo.num);
        if (!editable || !directStockActions(h).includes('edit') || h.expected!==editInfo.expected)
          throw new Error('原单已变更或不可修改，请重新查询');
      }
      if (audit && (h.num!==editInfo.num || h.btype!==info[1] || !Array.isArray(d.items) ||
          !d.items.length || !Array.isArray(h.actions))) throw new Error('原单不匹配，请重新查询或升级服务');
      $('be_num').value = editInfo.num;
      if (h.mdate) $('be_mdate').value = String(h.mdate).slice(0, 10);
      billWarehouses.restore($('be_wid'),h.wid);
      hints.refresh();
      if (btype === 'scrt') {
        $('ms_plan').value = h.plan_num || '';
        if (h.plan_num && $('ms_plan').value!==h.plan_num) throw new Error('原领用计划已不可用，请重新核对');
      }
      $('be_reason').value = h.reason || '';
      $('be_keyman').value = h.keyman || '';
      restoreItems(h,d.items || []);
      tools.setDocument(editInfo.num,audit ? h.audit || '已审核' : '已保存',audit || directMisc ? h.actions : ['edit'],false,h.period_closed,h.expected);
    });
  }

  function restoreItems(head, items) {
    $('ms_operator').value = head.operator || '';
    // 旧单可能单独填写了往来单位，不能用修改后的业务原因覆盖它。
    MISC_STATE.partner = directMisc && head.partner!==head.reason ? head.partner : '';
    MISC_STATE.items = items.map(it=>({
      pid:it.pid, pcode:it.pcode || '', pname:it.pname || '', unit:it.unit || '',
      spec:it.spec || hints.byId.get(it.pid)?.spec || '', qty:it.qty, price:it.price || 0, memo:it.memo || ''
    }));
    msRender();
  }

  function msAddItem(p, qty) {
    const data = { pid: p.id, pcode: p.code, pname: p.name, unit: p.unit || '', spec: p.spec || '', qty: qty, price: p.price_in || 0, memo: '' };
    MISC_STATE.items.push(data);
    msRender();
  }
  function msPick(list, qty) {
    dlgOpen('<h3>选择产品 (' + list.length + ' 个匹配)</h3><div style="max-height:50vh;overflow:auto"><table><tr><th>选择</th><th>编号</th><th>名称</th><th>规格</th><th>库存</th><th>进价</th></tr>' +
      list.map(function(p) {
        return '<tr><td><button class="btn" style="padding:2px 10px" data-pid="' + p.id + '">选</button></td>' +
          '<td>' + esc(p.code) + '</td><td>' + esc(p.name) + '</td><td>' + esc(p.spec || '') + '</td><td style="text-align:right">' + esc(hints.quantity(p.id)) + '</td><td>' + jxcUI.num(p.price_in) + '</td></tr>';
      }).join('') + '</table></div><div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button></div>');
    $('dlg').querySelectorAll('button[data-pid]').forEach(function(b) {
      b.onclick = function() {
        const p = hints.byId.get(Number(b.dataset.pid));
        if (!p) return;
        dlgClose();
        msAddItem(p, pageDecimal('be_qty', 1));
      };
    });
  }
  window.msRender = msRender;
  function msRender() {
    window.MS_ITEMS = MISC_STATE.items;
    entryForms.lines('ms', MISC_STATE.items, msRender, {memo:true, stock:hints.stock(), outgoing:info[2]<0});
  }
  function msSave() {
    const items = pageDocumentLines(MISC_STATE.items);
    if (!items.length) { alert('没有有效明细行'); return; }
    const wasEdit = MISC_STATE.editMode;
    const saveApi = wasEdit ? ('/api/misc/' + btype + '/' + encodeURIComponent(MISC_STATE.num)) : ('/api/misc/' + btype);
    const saveMethod = wasEdit ? 'PUT' : 'POST';
    tools.run(async () => {
      const body = {mdate: $('be_mdate').value, wid: parseInt($('be_wid').value),
        plan_num: btype === 'scrt' ? $('ms_plan').value : undefined,
        reason: $('be_reason').value, keyman: $('be_keyman').value, partner: MISC_STATE.partner || $('be_reason').value, items};
      const r = postedMisc && !wasEdit ? await tools.postMisc(btype,body) : await api(saveApi,saveMethod,body,tools.expected);
      if (!tools.active()) return;
      const approvedReplay = !wasEdit && r?.replayed===true && r.audit==='已审核';
      if (directMisc && wasEdit && (r?.ok!==1 || r.num!==MISC_STATE.num || !matchesPostedStatus(r) ||
          'billnum' in r || !miscTotalMatches(r,body) || typeof r.expected!=='string' ||
          !/^[a-f0-9]{64}$/.test(r.expected) || r.expected===tools.expected)) {
        throw Object.assign(new Error('修改结果未确认，请核对原单及库存流水'),{uncertain:true});
      }
      if (audit && (r?.ok!==1 || !r.num || (wasEdit && r.num!==MISC_STATE.num) || (r.audit!=='待审核' && !approvedReplay))) {
        throw Object.assign(new Error('保存结果未确认，请先核对出入库单'),{uncertain:true});
      }
      $('be_num').value = r.num || MISC_STATE.num;
      MISC_STATE.num = r.num || MISC_STATE.num;
      MISC_STATE.editMode = true;
      if (!await tools.saved(MISC_STATE.num,audit ? r.audit : '已保存','edit',r.expected,body)) return;
      entryForms.success((wasEdit ? '已修改 ' : r.replayed ? '已核实原单 ' : '已保存 ') + MISC_STATE.num);
    });
  }
  status(info[0] + ' — 录入完成后点【保存】');
}
