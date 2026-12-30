/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次5: 系统管理补全 ================= */

/* ---- 部门人员设置 ---- */
async function deptPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">部门人员设置</b> <button class="btn" onclick="nav(\'dept\')">刷新</button>';
  const depts = await api('/api/departments');
  const staff = await api('/api/staff');
  const deptOpts = depts.map(function(d){ return '<option value="' + d.id + '">' + esc(d.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="display:flex;gap:16px;padding:12px;align-items:flex-start">' +
    '<div style="width:220px"><b style="color:#2b528c">部门</b>' +
    '<div style="display:flex;gap:6px;margin:8px 0"><input id="dept_name" placeholder="部门名" style="flex:1"><button class="btn green" id="dept_add">加</button></div>' +
    '<table><tr><th>部门</th><th>操作</th></tr>' +
    depts.map(function(d){ return '<tr><td>' + esc(d.name) + '</td><td><button class="btn" style="padding:1px 6px;font-size:11px" data-dedit="' + d.id + '" data-dname="' + esc(d.name) + '">改</button> <button class="btn red" style="padding:1px 6px;font-size:11px" data-did="' + d.id + '">删</button></td></tr>'; }).join('') +
    '</table></div>' +
    '<div style="flex:1"><b style="color:#2b528c">人员</b>' +
    '<div class="frm" style="grid-template-columns:auto 1fr auto 1fr auto 1fr auto;max-width:760px;margin:8px 0">' +
    '<input id="st_name" placeholder="姓名">' +
    '<select id="st_dept"><option value="0">未分配</option>' + deptOpts + '</select>' +
    '<input id="st_pos" placeholder="职务">' +
    '<input id="st_phone" placeholder="电话">' +
    '<input id="st_sex" placeholder="性别" style="width:60px">' +
    '<input id="st_qq" placeholder="QQ" style="width:80px">' +
    '<input id="st_idcard" placeholder="身份证" style="width:130px">' +
    '<button class="btn green" id="st_add">添加</button></div>' +
    '<table><tr><th>姓名</th><th>部门</th><th>职务</th><th>电话</th><th>性别</th><th>QQ</th><th>身份证</th><th>操作</th></tr>' +
    staff.map(function(s){ return '<tr><td>' + esc(s.name) + '</td><td>' + esc(s.dept || '') + '</td><td>' + esc(s.position) + '</td><td>' + esc(s.phone) + '</td><td>' + esc(s.sex || '') + '</td><td>' + esc(s.qq || '') + '</td><td>' + esc(s.idcard || '') + '</td>' +
      '<td><button class="btn" style="padding:1px 6px;font-size:11px" data-sedit="' + s.id + '">改</button> <button class="btn red" style="padding:1px 6px;font-size:11px" data-sid="' + s.id + '">删</button></td></tr>'; }).join('') +
    '</table></div></div>';
  $('dept_add').onclick = function() {
    if (!$('dept_name').value.trim()) { alert('请输入部门名称'); return; }
    api('/api/departments', 'POST', { name: $('dept_name').value.trim() }).then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
  };
  $('st_add').onclick = function() {
    if (!$('st_name').value.trim()) { alert('请输入人员姓名'); return; }
    api('/api/staff', 'POST', { name: $('st_name').value.trim(), dept_id: parseInt($('st_dept').value || 0),
      position: $('st_pos').value, phone: $('st_phone').value, sex: $('st_sex').value,
      qq: $('st_qq').value, idcard: $('st_idcard').value, inservice: 1 }).then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
  };
  grid.querySelectorAll('button[data-dedit]').forEach(function(b) {
    b.onclick = function() {
      const did = parseInt(b.dataset.dedit);
      const d = depts.find(function(x){ return x.id === did; });
      if (!d) return;
      dlgOpen('<h3>修改部门</h3><div class="frm">' +
        '<label>部门名称</label><input id="de_name" value="' + esc(d.name) + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="de_save">保存</button></div>');
      $('de_save').onclick = function() {
        const name = $('de_name').value.trim();
        if (!name) { alert('请输入部门名称'); return; }
        api('/api/departments/' + did, 'PUT', { name: name }).then(function(){ dlgClose(); nav('dept'); }).catch(function(e){ alert(e.message); });
      };
    };
  });
  grid.querySelectorAll('button[data-sedit]').forEach(function(b) {
    b.onclick = function() {
      const sid = parseInt(b.dataset.sedit);
      const s = staff.find(function(x){ return x.id === sid; });
      if (!s) return;
      const opts = '<option value="0">未分配</option>' + depts.map(function(d){ return '<option value="' + d.id + '"' + (d.id === s.dept_id ? ' selected' : '') + '>' + esc(d.name) + '</option>'; }).join('');
      dlgOpen('<h3>修改人员</h3><div class="frm">' +
        '<label>姓名</label><input id="se_name" value="' + esc(s.name) + '">' +
        '<label>部门</label><select id="se_dept">' + opts + '</select>' +
        '<label>职务</label><input id="se_pos" value="' + esc(s.position || '') + '">' +
        '<label>电话</label><input id="se_phone" value="' + esc(s.phone || '') + '">' +
        '<label>性别</label><input id="se_sex" value="' + esc(s.sex || '') + '">' +
        '<label>QQ</label><input id="se_qq" value="' + esc(s.qq || '') + '">' +
        '<label>身份证</label><input id="se_idcard" value="' + esc(s.idcard || '') + '">' +
        '<label>状态</label><select id="se_stop"><option value="0"' + (s.stop ? '' : ' selected') + '>正常</option><option value="1"' + (s.stop ? ' selected' : '') + '>停用</option></select></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button><button class="btn green" id="se_save">保存</button></div>');
      $('se_save').onclick = function() {
        const name = $('se_name').value.trim();
        if (!name) { alert('请输入人员姓名'); return; }
        const body = { name: name, dept_id: parseInt($('se_dept').value || 0), position: $('se_pos').value, phone: $('se_phone').value,
          sex: $('se_sex').value, qq: $('se_qq').value, idcard: $('se_idcard').value, stop: parseInt($('se_stop').value),
          born: s.born || '', email: s.email || '', addr: s.addr || '', ticheng: s.ticheng || 0, inservice: s.inservice ? 1 : 0 };
        api('/api/staff/' + sid, 'PUT', body).then(function(){ dlgClose(); nav('dept'); }).catch(function(e){ alert(e.message); });
      };
    };
  });
  grid.querySelectorAll('button[data-did]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该部门?')) return;
      api('/api/departments/' + b.dataset.did, 'DELETE').then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
    };
  });
  grid.querySelectorAll('button[data-sid]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该人员?')) return;
      api('/api/staff/' + b.dataset.sid, 'DELETE').then(function(){ nav('dept'); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 综合信息设置 / 个性化设置 / 快递设置 (键值设置) ---- */
const SYS_CFG_PAGES = {
  general: ['综合信息设置', [
    ['sys_bill_prefix_sale', '销售单号前缀'], ['sys_bill_prefix_purchase', '采购单号前缀'],
    ['sys_print_copies', '打印份数'], ['sys_bill_rows', '单据默认行数'],
    ['sys_auto_pym', '自动拼音码(1开/0关)'], ['sys_warn_days', '库存预警天数']
  ]],
  personal: ['个性化设置', [
    ['ui_theme', '主题色(蓝/绿/紫)'], ['ui_default_wid', '默认仓库ID']
  ]],
  express: ['快递设置', [
    ['express_list', '快递公司(逗号分隔)']
  ]]
};

async function personalCfgPage(bar, grid) {
  const cur = await api('/api/sysconfig');
  var tabs = [];
  try { tabs = JSON.parse(cur.ui_home_tabs || '[]'); } catch (e) { tabs = []; }
  if (!Array.isArray(tabs)) tabs = [];
  const seen = {};
  const pages = [];
  document.querySelectorAll('#menu .item[data-pg], #menubar .item[data-pg]').forEach(function(el) {
    const pg = el.dataset.pg;
    if (pg && !seen[pg]) { seen[pg] = 1; pages.push([pg, el.textContent.trim()]); }
  });
  bar.innerHTML = '<b style="color:#2b528c">个性化设置</b>';
  var h = '<div style="padding:16px;max-width:850px">' +
    '<div class="frm" style="grid-template-columns:130px 220px;gap:8px 12px;margin-bottom:14px">' +
    '<label>主题色(蓝/绿/紫)</label><input id="pc_theme" value="' + esc(cur.ui_theme || '') + '">' +
    '<label>默认仓库ID</label><input id="pc_wid" value="' + esc(cur.ui_default_wid || '') + '">' +
    '</div>' +
    '<div style="font-size:14px;font-weight:bold;margin-bottom:6px">登录后默认打开的标签页</div>' +
    '<div style="font-size:12px;color:#888;margin-bottom:10px">勾选多个页面，登录后自动打开这些标签；不勾选则默认打开产品资料。</div>' +
    '<div id="pc_tabs" style="max-height:360px;overflow:auto;border:1px solid #dce3ec;border-radius:6px;padding:8px;display:grid;grid-template-columns:repeat(3,1fr);gap:6px 12px">';
  pages.forEach(function(p) {
    h += '<label style="font-size:13px;white-space:nowrap"><input type="checkbox" class="pc-tab" value="' + esc(p[0]) + '"' + (tabs.indexOf(p[0]) >= 0 ? ' checked' : '') + '> ' + esc(p[1]) + '</label>';
  });
  h += '</div><div class="dlgbtns" style="margin-top:14px"><button class="btn" id="pc_all">全选</button><button class="btn gray" id="pc_none">清空</button><button class="btn green" id="pc_save">保存设置</button></div></div>';
  grid.innerHTML = h;
  $('pc_all').onclick = function(){ document.querySelectorAll('.pc-tab').forEach(function(x){ x.checked = true; }); };
  $('pc_none').onclick = function(){ document.querySelectorAll('.pc-tab').forEach(function(x){ x.checked = false; }); };
  $('pc_save').onclick = function() {
    const selected = [];
    document.querySelectorAll('.pc-tab:checked').forEach(function(x){ selected.push(x.value); });
    api('/api/sysconfig', 'POST', { kv: { ui_theme: $('pc_theme').value, ui_default_wid: $('pc_wid').value, ui_home_tabs: JSON.stringify(selected) } })
      .then(function(){ alert('已保存，下次登录将按设置打开标签页'); })
      .catch(function(e){ alert(e.message); });
  };
  status('个性化设置 — 可配置登录默认标签页');
}

async function syscfgPage(kind, bar, grid) {
  if (kind === 'personal') return personalCfgPage(bar, grid);
  const info = SYS_CFG_PAGES[kind];
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>';
  const cur = await api('/api/sysconfig');
  let h = '<div style="padding:16px;max-width:520px"><div class="frm">';
  info[1].forEach(function(f) {
    h += '<label>' + f[1] + '</label><input id="cfg_' + f[0] + '" value="' + esc(cur[f[0]] || '') + '" placeholder="未设置">';
  });
  h += '</div><div class="dlgbtns"><button class="btn green" id="cfg_save">保存</button></div>';
  if (kind === 'express') {
    h += '<div style="margin-top:14px;font-size:13px;color:#888">示例: 顺丰,中通,圆通,申通,韵达,京东</div>';
  }
  h += '</div>';
  grid.innerHTML = h;
  $('cfg_save').onclick = function() {
    const kv = {};
    info[1].forEach(function(f) { kv[f[0]] = $('cfg_' + f[0]).value; });
    api('/api/sysconfig', 'POST', { kv: kv }).then(function(){ alert('已保存'); }).catch(function(e){ alert(e.message); });
  };
}

/* ---- 数据备份 ---- */
async function backupPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">数据备份</b>' +
    ' <button class="btn green" id="bk_now">立即全库备份</button>' +
    ' <button class="btn" onclick="nav(\'backup\')">刷新</button>' +
    ' <span style="font-size:12px;color:#888">请另存异机备份。网页恢复仅支持可信的 PostgreSQL 全库备份。</span>';
  $('bk_now').onclick = function() {
    if (!confirm('确认立即生成全库备份?')) return;
    api('/api/backup', 'POST').then(function(r) {
      if (r.warning) alert(r.warning);
      alert('全库备份完成!\n文件: ' + r.file + '\n大小: ' + (r.size / 1024).toFixed(0) + ' KB');
      nav('backup');
    }).catch(function(e) { alert(e.message); });
  };
  const cfg = await api('/api/backup/config');
  const rows = await api('/api/backups');
  let h = '<div style="padding:12px;max-width:1100px">' +
    '<div class="frm" style="grid-template-columns:auto 90px auto 90px auto 90px auto;align-items:center;margin-bottom:12px">' +
    '<label>每日备份时间(小时)</label><input id="bk_hour" type="number" min="0" max="23" value="' + cfg.hour + '">' +
    '<label>保留天数</label><input id="bk_days" type="number" min="0" value="' + cfg.keep_days + '">' +
    '<label>最大文件数</label><input id="bk_max" type="number" min="0" value="' + cfg.max_files + '">' +
    '<button class="btn green" id="bk_cfg">保存设置</button></div>' +
    '<div style="margin:8px 0;color:#666;font-size:12px">保留天数=3/7/X，0 表示不按天数清理；最大文件数=3/7/X，0 表示不按数量清理。</div>' +
    '<div style="margin:10px 0;padding:8px;background:#f5f8fc;border:1px solid #dbe6f3;border-radius:4px">' +
    '<input type="file" id="bk_file" accept=".sql.gz"> <button class="btn" id="bk_restore">导入恢复</button>' +
    ' <span style="font-size:12px;color:#888">恢复前暂停业务并备份现库。仅支持相同数据库结构版本。文件须与服务器备份目录中同名的 jxc_full_*.sql.gz 完全一致，异机恢复请先由管理员核验并放入。</span></div>' +
    '<table><tr><th>备份文件</th><th>大小</th><th>时间</th><th>格式</th><th>操作</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' + esc(r.name) + '</td><td style="text-align:right">' + (r.size / 1024).toFixed(0) + ' KB</td>' +
      '<td>' + (r.mtime ? new Date(r.mtime * 1000).toLocaleString() : '-') + '</td><td>' + esc(r.format || '') + '</td>' +
      '<td><a class="btn" style="padding:2px 8px;font-size:12px;text-decoration:none" href="/api/backup/' + encodeURIComponent(r.name) + '/download?token=' + encodeURIComponent(TOKEN) + '">下载</a> ' +
      '<button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.name) + '">删</button></td></tr>';
  });
  h += '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无备份</div>') + '</div>';
  grid.innerHTML = h;
  status('共 ' + rows.length + ' 个备份');
  $('bk_cfg').onclick = function() {
    const hour = parseInt($('bk_hour').value || 0);
    const days = parseInt($('bk_days').value || 0);
    const max = parseInt($('bk_max').value || 0);
    if (hour < 0 || hour > 23) { alert('备份小时必须在 0-23'); return; }
    if (days < 0 || max < 0) { alert('保留天数/文件数不能为负数'); return; }
    api('/api/backup/config', 'POST', { hour: hour, keep_days: days, max_files: max }).then(function() {
      alert('备份设置已保存'); nav('backup');
    }).catch(function(e) { alert(e.message); });
  };
  $('bk_restore').onclick = function() {
    const f = $('bk_file').files[0];
    if (!f) { alert('请选择备份文件'); return; }
    if (!confirm('将用备份文件覆盖当前数据库，确认继续?')) return;
    const fd = new FormData(); fd.append('file', f); fd.append('confirm', 'RESTORE');
    fetch('/api/backup/restore', { method: 'POST', headers: {Authorization: 'Bearer ' + TOKEN}, body: fd })
      .then(function(r) { return r.json().then(function(d) { if (!r.ok) throw new Error(d.detail || '恢复失败'); return d; }); })
      .then(function(d) { alert('恢复完成，请重新登录。\n' + d.file); location.reload(); })
      .catch(function(e) { alert('恢复失败: ' + e.message); });
  };
  grid.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除备份 ' + b.dataset.del + ' ?')) return;
      api('/api/backup/' + encodeURIComponent(b.dataset.del), 'DELETE').then(function(){ nav('backup'); }).catch(function(e){ alert(e.message); });
    };
  });
}

/* ---- 系统日志 ---- */
async function syslogPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">系统日志</b>' +
    ' <input id="sl_user" placeholder="操作员(可空)" style="width:140px">' +
    ' <input id="sl_action" placeholder="操作类型(可空)" style="width:140px">' +
    ' <button class="btn" id="sl_q">查询</button>' +
    ' <button class="btn" onclick="nav(\'syslog\')">刷新</button>';
  $('sl_q').onclick = loadSL;
  await loadSL();
  function loadSL() {
    api('/api/syslog?username=' + encodeURIComponent($('sl_user').value.trim()) +
        '&action=' + encodeURIComponent($('sl_action').value.trim())).then(function(rows) {
      let h = '<table><tr><th>时间</th><th>操作员</th><th>操作</th><th>详情</th></tr>';
      rows.forEach(function(r) {
        h += '<tr><td>' + esc(r.mdate) + '</td><td>' + esc(r.username) + '</td><td>' + esc(r.action) + '</td><td>' + esc(r.detail) + '</td></tr>';
      });
      grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无日志</div>');
      status('共 ' + rows.length + ' 条(最多显示500)');
    });
  }
}

/* ---- 系统初始化 ---- */
async function initPage(bar, grid) {
  bar.innerHTML = '<b style="color:#c0392b">系统初始化</b> <span style="font-size:12px;color:#c0392b">危险操作! 清空数据前请先备份!</span>';
  grid.innerHTML = '<div style="padding:16px;max-width:560px">' +
    '<div style="padding:12px;background:#fdeaea;border:1px solid #c0392b;border-radius:4px;color:#c0392b;font-size:13px;margin-bottom:12px">' +
    '此操作不可恢复! 执行前强烈建议先到【数据备份】备份一次。</div>' +
    '<div style="font-size:13px;line-height:2">' +
    '<label><input type="checkbox" id="in_bills"> 清空业务单据（购销、订单、报价、生产、库存单据、发票）</label><br>' +
    '<label><input type="checkbox" id="in_stock"> 清空库存及流水</label><br>' +
    '<label><input type="checkbox" id="in_products"> 清空商品资料(含BOM/协议价)</label><br>' +
    '<label><input type="checkbox" id="in_partners"> 清空客户/供应商资料</label></div>' +
    '<div style="margin-top:12px;font-size:13px"><label>输入 <b>RESET</b> 确认: <input id="in_confirm" autocomplete="off" style="width:120px"></label></div>' +
    '<div class="dlgbtns"><button class="btn red" id="in_go" disabled>执行初始化</button></div></div>';
  const fields = ['bills','stock','products','partners'].map(key => [key, $('in_' + key)]);
  const input = $('in_confirm'), button = $('in_go');
  function update() {
    button.disabled = input.disabled || input.value !== 'RESET' || !fields.some(([,box]) => box.checked);
  }
  for (const [,box] of fields) {
    box.checked = false;
    box.onchange = () => { input.value = ''; update(); };
  }
  input.value = '';
  input.oninput = update;
  button.onclick = async function() {
    update();
    if (button.disabled) return;
    const body = {confirm: input.value};
    for (const [key,box] of fields) {
      body['clear_' + key] = Number(box.checked);
      box.disabled = true;
    }
    input.disabled = button.disabled = true;
    try {
      const result = await api('/api/init_data', 'POST', body);
      for (const [,box] of fields) box.checked = false;
      alert('初始化完成, 已清空: ' + result.cleared.join(', '));
    } catch (error) {
      alert(error.message);
    } finally {
      for (const [,box] of fields) box.disabled = false;
      input.disabled = false;
      input.value = '';
      update();
    }
  };
}

/* ---- 数据导入(CSV) ---- */
async function importPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">数据导入</b> <span style="font-size:12px;color:#888">支持CSV文件(用Excel另存为CSV即可), 首行为表头, 已存在自动跳过</span>';
  grid.innerHTML = '<div style="padding:16px;max-width:640px">' +
    '<div class="frm">' +
    '<label>导入类型</label><select id="im_kind">' +
    (navGuard('products',true) ? '<option value="products">商品资料</option>' : '<option value="" disabled selected>请选择</option>') +
    (navGuard('customers',true) ? '<option value="customers">客户资料</option>' : '') +
    (navGuard('suppliers',true) ? '<option value="suppliers">供应商资料</option>' : '') + '</select>' +
    '<label>CSV文件</label><input type="file" id="im_file" accept=".csv,.txt"></div>' +
    '<div style="margin-top:10px;font-size:13px;color:#2b528c">商品CSV列: 编码,名称,拼音码,分类,规格,单位,进价,售价<br>' +
    '客户/供应商CSV列: 名称,全称,联系人,电话,手机,地址</div>' +
    '<div class="dlgbtns"><button class="btn green" id="im_go">开始导入</button></div>' +
    '<div id="im_result" style="margin-top:12px;color:#27863f"></div></div>';
  const kinds = $('im_kind'), file = $('im_file'), go = $('im_go'), result = $('im_result');
  kinds.onchange = function() {
    file.value = '';
    result.textContent = '';
    go.disabled = !kinds.value;
  };
  kinds.onchange();
  go.onclick = async function() {
    const kind = kinds.value;
    if (!kind || go.disabled) return;
    const f = file.files[0];
    if (!f) { alert('请选择CSV文件'); return; }
    go.disabled = kinds.disabled = file.disabled = true;
    result.textContent = '';
    try {
      const text = await f.text();
      if (!go.isConnected) return;
      const lines = text.split(/\r?\n/).filter(function(l){ return l.trim(); });
      if (lines.length < 2) { alert('文件为空或只有表头'); return; }
      const header = lines[0].split(',').map(function(s){ return s.trim(); });
      const FIELD_MAP = {
        products: ['code', 'name', 'pym', 'sort', 'spec', 'unit', 'price_in', 'price_sale'],
        customers: ['name', 'allname', 'person', 'phone', 'mobile', 'address'],
        suppliers: ['name', 'allname', 'person', 'phone', 'mobile', 'address']
      };
      const fields = FIELD_MAP[kind];
      const rows = [];
      for (let i = 1; i < lines.length; i++) {
        const cells = lines[i].split(',');
        const row = {};
        header.forEach(function(hd, k2) {
          const f = fields.find(function(x){ return x === hd || FIELD_LABEL[hd] === x; });
          if (f) row[f] = (cells[k2] || '').trim();
        });
        if (kind === 'products') {
          for (const key of ['price_in','price_sale']) {
            if (!row[key]) continue;
            try { row[key] = jxcUI.num(jxcAmount.check(row[key])); }
            catch (e) {
              result.textContent = '第 ' + (i+1) + ' 行' + (key === 'price_in' ? '进价' : '售价') + '有误，' + e.message;
              return;
            }
          }
        }
        if (Object.keys(row).length) rows.push(row);
      }
      if (!rows.length) { alert('没有解析到有效数据(检查表头是否匹配)'); return; }
      const r = await api('/api/import', 'POST', { kind, rows });
      result.textContent = '导入完成: 新增 ' + r.added + ' 条, 跳过(重复/无效) ' + r.skipped + ' 条';
    } catch (e) { result.textContent = '失败: ' + e.message; }
    finally { go.disabled = kinds.disabled = file.disabled = false; }
  };
}
const FIELD_LABEL = { '编码': 'code', '名称': 'name', '商品名称': 'name', '拼音码': 'pym', '分类': 'sort', '规格': 'spec', '单位': 'unit', '进价': 'price_in', '售价': 'price_sale', '全称': 'allname', '联系人': 'person', '电话': 'phone', '手机': 'mobile', '地址': 'address' };


/* ---- 客户类别/供应商类别管理 ---- */
const CS_CFG = { customers: ['客户类别设置', '客户'], suppliers: ['供应商类别设置', '供应商'] };
async function csPage(kind, bar, grid) {
  const info = CS_CFG[kind];
  bar.innerHTML = '<b style="color:#2b528c">' + info[0] + '</b>' +
    ' <input id="cs_name" placeholder="新类别名称">' +
    ' <button class="btn green" id="cs_add">新增类别</button>' +
    ' <button class="btn" onclick="nav(\'' + kind + '_sort\')">刷新</button>';
  $('cs_add').onclick = function() {
    if (!$('cs_name').value.trim()) { alert('请输入类别名称'); return; }
    api('/api/csort/' + kind, 'POST', { name: $('cs_name').value.trim() })
      .then(function(){ nav(kind + '_sort'); }).catch(function(e){ alert(e.message); });
  };
  const rows = await api('/api/csort/' + kind);
  let h = '<table><tr><th>ID</th><th>类别名称</th><th>操作</th></tr>';
  rows.forEach(function(r) {
    h += '<tr><td>' + r.id + '</td><td>' + esc(r.name) + '</td>' +
      '<td><button class="btn red" style="padding:2px 8px;font-size:12px" data-cid="' + r.id + '">删</button></td></tr>';
  });
  grid.innerHTML = h + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无类别</div>');
  status('共 ' + rows.length + ' 个类别');
  grid.querySelectorAll('button[data-cid]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该类别?')) return;
      api('/api/csort/' + kind + '/' + b.dataset.cid, 'DELETE').then(function(){ nav(kind + '_sort'); }).catch(function(e){ alert(e.message); });
    };
  });
}


/* ---- MRP运算查询(历史) ---- */
async function mrpLogPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">MRP运算查询</b>' +
    '<button class="btn" id="mrp_refresh">'+entryForms.icon('Refresh')+' 刷新</button>' +
    '<span id="mrp_scope"></span><span role="status" id="mrp_notice"></span>';
  const refresh=$('mrp_refresh'), scope=$('mrp_scope'), notice=$('mrp_notice');
  let loading=false, deleting=false, detailId=0;
  const path=row=>'/api/mrp/runs/'+encodeURIComponent(row.num);
  function message(text, failed=false) {
    notice.textContent=text;
    notice.style.color=failed?'#b63426':'#265d4a';
  }
  async function load() {
    if (deleting || !refresh.isConnected) return;
    const requestId=++detailId;
    loading=refresh.disabled=true;
    if ($('mrp_detail')) dlgClose();
    grid.innerHTML='';
    scope.textContent='';
    message('正在查询…');
    try {
      const data=await api('/api/mrp/runs?review=1');
      if (!refresh.isConnected || requestId!==detailId) return;
      if (!Array.isArray(data?.rows)) throw new Error('未能核对运算记录，请刷新页面');
      const rows=data.rows;
      let html='<table><tr><th>操作</th><th>单号</th><th>运算时间</th><th>来源</th><th>成品ID</th><th>计划数量</th><th>说明</th><th>操作员</th></tr>';
      rows.forEach(r=>{
        const manual=r.pid>0 && r.plan_qty>0;
        html+='<tr><td><button class="btn" data-view="'+esc(r.num)+'">'+entryForms.icon('View')+' 查看</button>' +
          (r.expected?' <button class="btn red" data-del="'+esc(r.num)+'">'+entryForms.icon('Delete')+' 删除</button>':'') +
          '</td><td>'+esc(r.num)+'</td><td>'+esc(r.makedate || r.mdate)+'</td><td>'+(manual?'手动计划':'订单汇总') +
          '</td><td>'+(manual?esc(r.pid):'-')+'</td><td style="text-align:right">'+(manual?jxcUI.num(r.plan_qty):'-') +
          '</td><td>'+esc(r.note)+'</td><td>'+esc(r.operator)+'</td></tr>';
      });
      grid.innerHTML=html+'</table>';
      grid.querySelectorAll('tr:not(:first-child)').forEach((tr,i)=>{
        const row=rows[i];
        tr.querySelector('[data-view]').onclick=()=>view(row);
        const del=tr.querySelector('[data-del]');
        if (del) del.onclick=()=>remove(row);
      });
      scope.textContent=data.manual_only?'仅手动计划':'';
      message(rows.length?'共 '+rows.length+' 条记录':'暂无保存的运算结果');
      status(notice.textContent);
    } catch (e) {
      if (refresh.isConnected && requestId===detailId) message(e.message,true);
    } finally {
      if (requestId===detailId) loading=refresh.disabled=false;
    }
  }
  async function view(row) {
    if (loading || deleting) return;
    const id=++detailId;
    try {
      const d=await api(path(row));
      if (id!==detailId || !refresh.isConnected) return;
      if (d.num!==row.num || !Array.isArray(d.result)) throw new Error('记录已变化，请刷新后核对');
      dlgOpen('<h3 id="mrp_detail">MRP运算 '+esc(d.num)+'</h3>' +
        '<div class="billhead"><label>运算时间</label><span>'+esc(d.makedate || d.mdate)+'</span>' +
        '<label>说明</label><span>'+esc(d.note)+'</span><label>操作员</label><span>'+esc(d.operator)+'</span></div>' +
        mrpTable(d.result)+'<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">关闭</button></div>');
    } catch (e) {
      if (id===detailId && refresh.isConnected) message(e.message,true);
    }
  }
  async function remove(row) {
    if (!row.expected || loading || deleting) return;
    ++detailId;
    deleting=refresh.disabled=true;
    try {
      await ElementPlus.ElMessageBox.confirm('删除运算记录 '+row.num+'？该操作不可撤销。','确认删除',
        {type:'warning',confirmButtonText:'确认删除',cancelButtonText:'取消'});
    } catch {
      deleting=refresh.disabled=false;
      return;
    }
    if (!refresh.isConnected) return;
    grid.querySelectorAll('button').forEach(b=>{ b.disabled=true; });
    message('正在删除…');
    try {
      await api(path(row),'DELETE',null,row.expected);
    } catch (e) {
      if (refresh.isConnected) {
        grid.innerHTML='';
        message(e.uncertain?'删除结果未确认，请刷新后核对 '+row.num:e.message,true);
      }
      return;
    } finally { deleting=refresh.disabled=false; }
    await load();
  }
  grid.refreshQuery=load;
  refresh.onclick=load;
  await load();
}
