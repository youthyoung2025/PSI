/* ================= 字典管理 + 类别树形化(覆盖旧 generalPage/catPage) ================= */

const DICT_TABS = [['unit', '产品单位'], ['spec', '产品规格'], ['color', '产品颜色'], ['brand', '产品品牌'], ['price_name', '售价名称'], ['discount_level', '折扣等级']];

async function generalPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品字典设置</b> <span style="font-size:12px;color:#888">产品单位/规格/颜色/品牌/售价名称/折扣等级 字典管理 — 产品资料的下拉选项来自这里</span>';
  grid.innerHTML = '<div style="background:#fff;border:1px solid #dde3ea;border-radius:8px;margin:10px;padding:10px">' +
    '<div style="display:flex;gap:2px;border-bottom:2px solid #3a6ea5" id="dict_tabs">' +
    DICT_TABS.map(function(t, i) {
      return '<div class="dict-tab" data-t="' + t[0] + '" style="padding:8px 18px;cursor:pointer;font-size:13px;' +
        (i === 0 ? 'background:#3a6ea5;color:#fff' : 'color:#555') + '">' + t[1] + '</div>';
    }).join('') + '</div>' +
    '<div style="display:flex;gap:8px;margin:10px 0">' +
    '<input id="dict_name" placeholder="名称" style="width:220px">' +
    '<button class="btn green" id="dict_add">新增</button>' +
    '<button class="btn" onclick="nav(\'general\')">刷新</button></div>' +
    '<div id="dict_list"></div>' +
    '<div class="dlgbtns" style="justify-content:flex-start"><button class="btn gray" onclick="nav(\'general\')">关闭(E)</button></div>';
  let curType = 'unit';
  grid.querySelectorAll('.dict-tab').forEach(function(el) {
    el.onclick = function() {
      grid.querySelectorAll('.dict-tab').forEach(function(x) { x.style.background = ''; x.style.color = '#555'; });
      el.style.background = '#3a6ea5'; el.style.color = '#fff';
      curType = el.dataset.t;
      loadDict();
    };
  });
  $('dict_add').onclick = function() {
    if (!$('dict_name').value.trim()) { alert('请输入名称'); return; }
    api('/api/dict/' + curType, 'POST', { name: $('dict_name').value.trim() })
      .then(function(){ $('dict_name').value = ''; loadDict(); })
      .catch(function(e) { alert(e.message); });
  };
  loadDict();
  async function loadDict() {
    const rows = await api('/api/dict/' + curType);
    $('dict_list').innerHTML = '<table><tr><th>序</th><th>名称</th><th>排序码</th><th>删除</th></tr>' +
      rows.map(function(r, i) {
        return '<tr><td style="text-align:center;width:40px">' + (i + 1) + '</td><td>' + esc(r.name) + '</td>' +
          '<td style="text-align:center">' + r.sortcode + '</td>' +
          '<td><button class="btn red" style="padding:2px 8px;font-size:12px" data-n="' + esc(r.name) + '">删</button></td></tr>';
      }).join('') + '</table>' + (rows.length ? '' : '<div style="padding:10px;color:#888">暂无(点【新增】添加)</div>');
    $('dict_list').querySelectorAll('button[data-n]').forEach(function(b) {
      b.onclick = function() {
        if (!confirm('删除 ' + b.dataset.n + ' ?')) return;
        api('/api/dict/' + curType + '/' + encodeURIComponent(b.dataset.n), 'DELETE').then(function(){ loadDict(); }).catch(function(e){ alert(e.message); });
      };
    });
  }
}

/* ---- 产品类别设置(树形: 上级类别+排序码) ---- */
async function catPage(bar, grid) {
  bar.innerHTML = '<b style="color:#2b528c">产品类别设置</b>' +
    ' <span style="font-size:12px;color:#888">支持上级类别(树形)+排序码; 类别名不能重复</span>' +
    ' <button class="btn" onclick="nav(\'categories\')">刷新</button>';
  const rows = await api('/api/categories');
  const catOpts = '<option value="TOP">TOP(顶级)</option>' + rows.map(function(r){ return '<option value="' + esc(r.name) + '">' + esc(r.name) + '</option>'; }).join('');
  grid.innerHTML = '<div style="padding:10px"><div class="frm" style="grid-template-columns:90px 1fr 90px 1fr 70px auto;max-width:720px">' +
    '<label>类别名称</label><input id="cat_name">' +
    '<label>上级类别</label><select id="cat_parent">' + catOpts + '</select>' +
    '<label>排序码</label><input id="cat_sort" type="number" value="0">' +
    '<label></label><button class="btn green" id="cat_save">保存</button></div>' +
    '<table style="margin-top:12px"><tr><th>ID</th><th>类别名称</th><th>上级类别</th><th>排序码</th><th>操作</th></tr>' +
    rows.map(function(r) {
      return '<tr><td>' + r.id + '</td><td>' + esc(r.name) + '</td><td>' + esc(r.parent || 'TOP') + '</td><td style="text-align:center">' + (r.sortcode || 0) + '</td>' +
        '<td><button class="btn" style="padding:2px 8px;font-size:12px" data-eid="' + r.id + '" data-en="' + esc(r.name) + '" data-ep="' + esc(r.parent || 'TOP') + '" data-es="' + (r.sortcode || 0) + '">改</button> ' +
        '<button class="btn red" style="padding:2px 8px;font-size:12px" data-del="' + r.id + '">删</button></td></tr>';
    }).join('') + '</table></div>';
  $('cat_save').onclick = function() {
    if (!$('cat_name').value.trim()) { alert('请输入类别名称'); return; }
    api('/api/categories', 'POST', { name: $('cat_name').value.trim(), parent: $('cat_parent').value, sortcode: parseInt($('cat_sort').value || 0) })
      .then(function(){ nav('categories'); }).catch(function(e){ alert(e.message); });
  };
  grid.querySelectorAll('button[data-del]').forEach(function(b) {
    b.onclick = function() {
      if (!confirm('删除该类别?')) return;
      api('/api/categories/' + b.dataset.del, 'DELETE').then(function(){ nav('categories'); }).catch(function(e){ alert(e.message); });
    };
  });
  grid.querySelectorAll('button[data-eid]').forEach(function(b) {
    b.onclick = function() {
      dlgOpen('<h3>修改类别</h3><div class="frm">' +
        '<label>类别名称</label><input id="ce_name" value="' + b.dataset.en + '">' +
        '<label>上级类别</label><select id="ce_parent"><option value="TOP">TOP(顶级)</option>' + rows.filter(function(r){ return r.name !== b.dataset.en; }).map(function(r2){ return '<option value="' + esc(r2.name) + '"' + (r2.name === b.dataset.ep ? ' selected' : '') + '>' + esc(r2.name) + '</option>'; }).join('') + '</select>' +
        '<label>排序码</label><input id="ce_sort" type="number" value="' + b.dataset.es + '"></div>' +
        '<div class="dlgbtns"><button class="btn gray" onclick="dlgClose()">取消</button>' +
        '<button class="btn green" id="ce_save">保存</button></div>');
      $('ce_save').onclick = function() {
        api('/api/categories/' + b.dataset.eid, 'PUT', { name: $('ce_name').value.trim(), parent: $('ce_parent').value, sortcode: parseInt($('ce_sort').value || 0) })
          .then(function(){ dlgClose(); nav('categories'); }).catch(function(e){ alert(e.message); });
      };
    };
  });
}
