/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md. */
/* ================= 批次8: 查询分析器/锁定系统/帮助手册 + 银行查询BQ ================= */

/* 银行收付款查询页(复用BQ引擎) */
if (typeof BQ_CFG !== 'undefined') {
  BQ_CFG.q_s_pay = { title: '供应商付款查询', api: '/api/bank/bills?btype=' + encodeURIComponent('付款单'), del: true,
    cols: [['num','单号'],['mdate','日期'],['account','账户'],['partner','供应商'],['amount','金额'],['way','方式'],['memo','备注'],['operator','操作员']],
    mod: 'bank', delApi: '/api/bank/bill/' };
  BQ_CFG.q_c_rec = { title: '客户收款查询', api: '/api/bank/bills?btype=' + encodeURIComponent('收款单'), del: true,
    cols: [['num','单号'],['mdate','日期'],['account','账户'],['partner','客户'],['amount','金额'],['way','方式'],['memo','备注'],['operator','操作员']],
    mod: 'bank', delApi: '/api/bank/bill/' };
}

/* ---- 查询分析器(管理员) ---- */
async function sqlPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">查询分析器</b>' +
    ' <span style="font-size:12px;color:#c0392b">仅管理员 · 只读 SELECT/PRAGMA · 最多返回500行</span>';
  grid.innerHTML = '<div style="padding:10px">' +
    '<textarea id="sql_text" style="width:100%;height:110px;font-family:Consolas,monospace;font-size:13px;border:1px solid #c0c8d4;border-radius:4px;padding:8px">SELECT * FROM products LIMIT 20</textarea>' +
    '<div class="dlgbtns"><button class="btn green" id="sql_run">执行 (Ctrl+Enter)</button></div>' +
    '<div id="sql_result" style="margin-top:12px"></div></div>';
  $('sql_run').onclick = runSql;
  $('sql_text').addEventListener('keydown', function(e) {
    if (e.ctrlKey && e.key === 'Enter') runSql();
  });
  function runSql() {
    api('/api/query', 'POST', { sql: $('sql_text').value }).then(function(r) {
      let h = '<table><tr>' + r.cols.map(function(c2){ return '<th>' + esc(c2) + '</th>'; }).join('') + '</tr>';
      r.rows.forEach(function(row) {
        h += '<tr>' + r.cols.map(function(c2) { return '<td>' + esc(row[c2]) + '</td>'; }).join('') + '</tr>';
      });
      $('sql_result').innerHTML = h + '</table>';
      status('返回 ' + r.count + ' 行');
    }).catch(function(e) { $('sql_result').innerHTML = '<div style="color:#c0392b;padding:8px">' + esc(e.message) + '</div>'; });
  }
}

/* ---- 锁定系统 ---- */
function lockSystem() {
  const old = document.getElementById('lock_overlay');
  if (old) return;
  const ov = document.createElement('div');
  ov.id = 'lock_overlay';
  ov.style.cssText = 'position:fixed;inset:0;background:linear-gradient(135deg,#1a3350,#2b528c);z-index:9999;display:flex;align-items:center;justify-content:center';
  ov.innerHTML = '<div style="background:#fff;border-radius:10px;padding:34px 40px;width:320px;text-align:center">' +
    '<div style="font-size:40px">🔒</div>' +
    '<h3 style="color:#2b528c;margin:10px 0">系统已锁定</h3>' +
    '<div style="font-size:13px;color:#666;margin-bottom:14px">操作员: ' + esc(ME ? ME.realname : '') + '</div>' +
    '<input id="lock_pass" type="password" placeholder="输入密码解锁" style="width:100%;padding:9px;border:1px solid #c0c8d4;border-radius:4px;box-sizing:border-box">' +
    '<button class="btn green" style="width:100%;margin-top:12px;padding:9px" id="lock_unlock">解锁</button>' +
    '<div id="lock_err" style="color:#c0392b;font-size:12px;margin-top:8px"></div></div>';
  document.body.appendChild(ov);
  $('lock_pass').focus();
  function tryUnlock() {
    api('/api/login', 'POST', { username: ME.username, password: $('lock_pass').value }).then(async function(session) {
      await fetch('/api/logout', { method: 'POST', headers: {Authorization: 'Bearer ' + session.token} });
      ov.remove();
    }).catch(function() {
      $('lock_err').textContent = '密码错误';
    });
  }
  $('lock_unlock').onclick = tryUnlock;
  $('lock_pass').addEventListener('keydown', function(e) { if (e.key === 'Enter') tryUnlock(); });
}

/* ---- 帮助手册 ---- */
function helpPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">帮助手册</b>';
  grid.innerHTML = '<div style="padding:20px;max-width:760px;font-size:14px;line-height:2">' +
    '<h3 style="color:#2b528c">快速上手</h3>' +
    '<b>1. 基础资料</b>: 先录 入产品资料(建议填拼音码方便检索)、客户、供应商、仓库。<br>' +
    '<b>2. 采购流程</b>: 采购订单 → 转采购入库单(库存自动增加、应付账款自动累计) → 付款单(银行账户扣款、应付减少)。<br>' +
    '<b>3. 销售流程</b>: 销售报价单 → 转销售订单 → 转销售出库单(库存自动扣减、应收账款自动累计) → 收款单。<br>' +
    '<b>4. 生产流程</b> 设置产品 BOM → 生成材料领用计划 → 审核生产领料扣减原料 → 关联同一计划审核入库，只增加成品。余料按原计划退回。<br>' +
    '<b>5. 库存</b>: 库存盘点(账面vs实盘)、调拨、报损报溢、其它出入库。<br>' +
    '<b>6. 打印</b>: 打印模板设计里拖拽字段设计单据样式 → 单据查询里点打印。<br>' +
    '<b>7. 数据安全</b>: 系统管理 → 数据备份, 定期备份; 数据导入支持CSV批量导入资料。<br>' +
    '<b>8. 权限</b>: 操作员管理里按模块勾选权限, 保存即时生效。<br>' +
    '<h3 style="color:#2b528c">常见问题</h3>' +
    '· 单据删除会自动回冲库存和应收应付, 不需手工调整。<br>' +
    '· 应收=销售累计-收款累计; 应付=采购累计-付款累计。<br>' +
    '· 库存不足时出库/领料会被拦截, 请先入库。<br>' +
    '· 局域网其它电脑访问 http://服务器IP:8899<br>' +
    '<h3 style="color:#2b528c">快捷键</h3>' +
    '· 登录页/锁屏: 回车提交<br>· 查询分析器: Ctrl+Enter 执行<br>' +
    '</div>';
}


/* 供应商/客户发票查询(BQ) */
BQ_CFG.q_s_inv = { title: '供应商发票查询', api: '/api/invoices?itype=' + encodeURIComponent('供应商发票'), del: true,
  cols: [['num','单号'],['mdate','日期'],['partner','供应商'],['amount','金额'],['billnum','关联单号'],['invoicenum','发票号码'],['memo','备注']],
  mod: 'bank', delApi: '/api/invoices/' };
BQ_CFG.q_c_inv = { title: '客户发票查询', api: '/api/invoices?itype=' + encodeURIComponent('客户发票'), del: true,
  cols: [['num','单号'],['mdate','日期'],['partner','客户'],['amount','金额'],['billnum','关联单号'],['invoicenum','发票号码'],['memo','备注']],
  mod: 'bank', delApi: '/api/invoices/' };

/* ---- 银行存取款(合并页) ---- */
async function bankAccessPage(bar, grid) {
  const tools = entryForms.toolbar(bar,grid,{prefix:'ba',title:'银行存取款',query:'bank_flow',saveId:'ba_go',
    extra:entryForms.button('ba_export','全部流水导出','Download')});
  financeExport($('ba_export'),'bankflow',()=>({}),'银行流水账');
  const accounts = (await api('/api/bank/accounts')).filter(a=>!a.stop);
  const acctOpts = accounts.map(a=>'<option value="'+esc(a.name)+'">'+esc(a.name)+(a.balance==null?'':' (余额'+jxcUI.money(a.balance)+')')+'</option>').join('');
  grid.innerHTML = '<div style="padding:10px;max-width:600px"><div class="frm">' +
    '<label>类型</label><select id="ba_type"><option>银行存款</option><option>银行取款</option></select>' +
    '<label>日期</label><input id="b_date" type="date" value="' + jxcUI.today() + '">' +
    '<label>账户</label><select id="b_account">' + acctOpts + '</select>' +
    '<label>金额</label><input id="b_amount" type="number" step="any" value="0">' +
    '<label>方式</label><select id="b_way"><option>现金</option><option>银行转账</option><option>微信</option><option>支付宝</option></select>' +
    '<label>备注</label><input id="b_memo"></div>' +
    '<div style="margin-top:14px"><b style="color:#2b528c">存取款记录</b></div><div id="ba_list"></div></div>';
  $('ba_go').onclick = function() {
    tools.run(async () => {
      const r = await api('/api/bank/bill', 'POST', { mdate: $('b_date').value, btype: $('ba_type').value,
      account: $('b_account').value, amount: pageDecimal('b_amount'),
      way: $('b_way').value, memo: $('b_memo').value });
      if (!tools.active()) return;
      entryForms.success('已保存 ' + r.num);
      await loadBA();
    });
  };
  loadBA();
  async function loadBA() {
    const rows = await Promise.all(['银行存款','银行取款'].map(type=>api('/api/bank/bills?btype='+encodeURIComponent(type))));
    const list = rows.flat().sort((a,b)=>(b.makedate||'').localeCompare(a.makedate||''));
    const el = $('ba_list');
    if (!el) return;
    let h = '<table><tr><th>操作</th><th>单号</th><th>日期</th><th>类型</th><th>账户</th><th>金额</th><th>方式</th><th>操作员</th></tr>';
    list.forEach(function(r) {
      h += '<tr><td><button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + esc(r.num) + '">删</button></td>' +
        '<td>' + esc(r.num) + '</td><td>' + esc(r.mdate) + '</td><td>' + esc(r.btype) + '</td>' +
        '<td>' + esc(r.account) + '</td><td style="text-align:right">' + jxcUI.money(r.amount) + '</td><td>' + esc(r.way) + '</td><td>' + esc(r.operator) + '</td></tr>';
    });
    el.innerHTML = h + '</table>' + (list.length ? '' : '<div style="padding:10px;color:#888">暂无存取款记录</div>');
    el.querySelectorAll('button[data-del]').forEach(function(b) {
      b.onclick = function() {
        if (!confirm('删除 ' + b.dataset.del + ' ?\n账户余额将自动回冲!')) return;
        api('/api/bank/bill/' + b.dataset.del, 'DELETE').then(function(){ loadBA(); }).catch(function(e){ alert(e.message); });
      };
    });
  }
}

/* ---- 短信发送(配置页, 发送需接入短信服务商) ---- */
async function smsPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">短信发送</b>';
  const admin = !!ME?.is_admin;
  const cur = admin ? await api('/api/sysconfig?section=sms') : {};
  grid.innerHTML = '<div style="padding:16px;max-width:560px">' +
    '<div style="padding:10px;background:#fff3cd;border:1px solid #d4a017;border-radius:4px;font-size:13px;color:#8a6d00;margin-bottom:12px">' +
    '发送短信需要接入短信服务商(阿里云/腾讯云/梦网等)。当前版本提供服务商参数配置与发送记录保存, 接入服务商API后即可启用真实发送。</div>' +
    '<div class="frm">' +
    (admin ? '<label>服务商</label><select id="sms_provider"><option>阿里云</option><option>腾讯云</option><option>梦网</option></select>' +
    '<label>AccessKey</label><input id="sms_key" value="' + esc(cur.sms_key || '') + '">' +
    '<label>密钥</label><input id="sms_secret" type="password" value="' + esc(cur.sms_secret || '') + '">' +
    '<label>签名</label><input id="sms_sign" value="' + esc(cur.sms_sign || '') + '">' : '') +
    '<label>手机号</label><input id="sms_mobile" placeholder="接收手机号">' +
    '<label>内容</label><textarea id="sms_content" style="height:60px">您的订单已发货</textarea></div>' +
    '<div class="dlgbtns">' + (admin ? '<button class="btn green" id="sms_save">保存配置</button>' : '') +
    '<button class="btn" id="sms_send">发送(记录模式)</button></div>' +
    '<div id="sms_result" style="margin-top:10px;color:#27863f;font-size:13px"></div></div>';
  if (admin && cur.sms_provider) $('sms_provider').value = cur.sms_provider;
  if (admin) $('sms_save').onclick = function() {
    api('/api/sysconfig', 'POST', { kv: { sms_provider: $('sms_provider').value, sms_key: $('sms_key').value,
      sms_secret: $('sms_secret').value, sms_sign: $('sms_sign').value } })
      .then(function(){ $('sms_result').textContent = '服务商配置已保存'; }).catch(function(e){ alert(e.message); });
  };
  $('sms_send').onclick = function() {
    if (!$('sms_mobile').value) { alert('请输入手机号'); return; }
    api('/api/sysconfig', 'POST', { kv: { sms_last_to: $('sms_mobile').value, sms_last_content: $('sms_content').value } })
      .then(function() {
        $('sms_result').textContent = '已记录发送请求(未接入服务商, 实际发送需配置API密钥并开通服务): ' + $('sms_mobile').value;
      }).catch(function(e) { alert(e.message); });
  };
}
