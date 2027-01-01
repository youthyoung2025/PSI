/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.3-local. See CHANGELOG.md. */
/* ================= 业务增强中心 (审批/成本/信用 一体化管理页) ================= */
const __VUE_BIZ_TPL = `
<div class="vp-wrap">
  <div class="vp-toolbar"><b style="color:#2f6fb3;font-size:15px">业务增强中心</b>
    <el-tag type="info" style="margin-left:8px">审批流 · 成本核算 · 信用管控</el-tag>
    <el-button style="margin-left:auto" :icon="Refresh" :disabled="flowSaving || !!glSaving || modes.cost.saving || modes.credit.saving || !!snSaving || !!tierSaving" @click="refreshTab">刷新</el-button>
  </div>
  <el-tabs v-model="tab" @tab-change="tabChanged" style="padding:0 12px;flex:1;overflow:auto">
    <!-- 审批待办 -->
    <el-tab-pane lazy label="审批待办" name="pending">
      <el-alert :title="pendingError || (pendingLoading ? '正在查询审批待办' : '当前待审批 ' + pending.length + ' 张单据')"
        :type="pendingError?'error':'info'" :closable="false" style="margin-bottom:8px"/>
      <biz-list :rows="pending" style="width:100%">
        <el-table-column prop="billnum" label="单据编号" width="170"/>
        <el-table-column prop="btype" label="单据类型" width="110"/>
        <el-table-column prop="level" label="当前级别" width="90" align="center"/>
        <el-table-column prop="approver" label="指派人" width="110"/>
        <el-table-column label="操作" width="110" align="center">
          <template #default="s"><el-button type="primary" size="small" :disabled="approving || !!glSaving" @click="approve(s.row)">审批通过</el-button></template>
        </el-table-column>
      </biz-list>
    </el-tab-pane>
    <!-- 流程配置 -->
    <el-tab-pane v-if="canManageFlow" lazy label="审批流程配置" name="flow">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px">
        <span>单据类型</span>
        <el-select v-model="flowType" aria-label="单据类型" style="width:140px" :disabled="flowSaving" @change="loadFlow">
          <el-option label="销售单" value="销售单"/><el-option label="采购单" value="采购单"/>
        </el-select>
        <el-button type="primary" plain :disabled="!flowOriginal || flowSaving" @click="addLevel">添加审批级</el-button>
        <el-button type="success" :disabled="!flowOriginal" :loading="flowSaving" @click="saveFlow">保存流程</el-button>
        <span class="vb-tip">(0 级=不启用审批，直接审核)</span>
      </div>
      <el-table ref="flowTable" :data="flowLevels" highlight-current-row border size="small" style="width:640px">
        <el-table-column prop="level" label="级别" width="80" align="center"/>
        <el-table-column label="审批人账号" >
          <template #default="s"><el-input v-model="s.row.approver" @focus="$refs.flowTable.setCurrentRow(s.row)" size="small" :disabled="flowSaving" placeholder="留空=任意管理员"/></template>
        </el-table-column>
        <el-table-column label="操作" width="90" align="center">
          <template #default="s"><el-button type="danger" link :disabled="flowSaving" @click.stop="$refs.flowTable.setCurrentRow();flowLevels.splice(s.$index,1);reindex()">删除</el-button></template>
        </el-table-column>
      </el-table>
    </el-tab-pane>
    <!-- 成本核算 -->
    <el-tab-pane v-if="canCost" lazy label="成本核算" name="cost">
      <el-alert v-if="modes.cost.notice" :title="modes.cost.notice" type="warning" :closable="false" show-icon/>
      <div style="display:flex;gap:10px;align-items:center;margin-bottom:10px">
        <span>核算方法</span>
        <el-radio-group :model-value="modes.cost.value" :disabled="!modes.cost.expected || modes.cost.saving" @change="v=>saveMode('cost',v)">
          <el-radio-button value="moving">移动加权</el-radio-button>
          <el-radio-button value="fifo">先进先出(FIFO)</el-radio-button>
        </el-radio-group>
        <span class="vb-tip">库存估值合计: <b class="vb-amt">{{ modes.cost.expected ? $decimal.num(valuation.total) : '待核对' }}</b></span>
      </div>
      <el-row :gutter="12">
        <el-col :span="12">
          <div style="font-weight:600;margin-bottom:6px">库存成本估值</div>
          <biz-list :rows="valuation.rows" max-height="380" :empty-text="modes.cost.expected ? '暂无库存' : '待核对'">
            <el-table-column prop="code" label="编码" width="100"/>
            <el-table-column prop="name" label="名称" min-width="130"/>
            <el-table-column prop="warehouse" label="仓库" width="90"/>
            <el-table-column prop="qty" label="数量" width="80" align="right" :formatter="$decimal.column"/>
            <el-table-column prop="cost" label="成本价" width="90" align="right"><template #default="s">{{ $decimal.money(s.row.cost) }}</template></el-table-column>
            <el-table-column prop="amount" label="金额" width="100" align="right"><template #default="s">{{ $decimal.money(s.row.amount) }}</template></el-table-column>
          </biz-list>
        </el-col>
        <el-col :span="12">
          <div style="font-weight:600;margin-bottom:6px">FIFO 批次层</div>
          <biz-list :rows="layers" max-height="380" :empty-text="modes.cost.expected ? '暂无成本层' : '待核对'">
            <el-table-column prop="code" label="编码" width="100"/>
            <el-table-column prop="name" label="名称" min-width="120"/>
            <el-table-column prop="qty_remain" label="剩余" width="80" align="right" :formatter="$decimal.column"/>
            <el-table-column prop="unit_cost" label="单价" width="90" align="right" :formatter="$decimal.column"/>
            <el-table-column prop="mdate" label="批次日期" width="120"/>
          </biz-list>
        </el-col>
      </el-row>
    </el-tab-pane>
    <!-- 信用看板 -->
    <el-tab-pane v-if="canCredit" lazy label="信用看板" name="credit">
      <el-alert v-if="modes.credit.notice" :title="modes.credit.notice" type="warning" :closable="false" show-icon/>
      <div style="display:flex;gap:10px;align-items:center;margin-bottom:10px">
        <span>管控模式</span>
        <el-select :model-value="modes.credit.value" :disabled="!modes.credit.expected || modes.credit.saving"
                   placeholder="待核对" style="width:150px" @change="v=>saveMode('credit',v)">
          <el-option label="关闭" value="off"/><el-option label="仅提示" value="warn"/><el-option label="超额拦截" value="block"/>
        </el-select>
        <span v-if="modes.credit.expected" class="vb-tip">超额客户: <b style="color:#d9534f">{{ credit.filter(c=>c.over).length }}</b> / {{ credit.length }}</span>
      </div>
      <biz-list :rows="credit" :empty-text="modes.credit.expected ? '暂无客户' : '待核对'">
        <el-table-column prop="name" label="客户" min-width="160"/>
        <el-table-column prop="receivable" label="应收(欠款)" width="130" align="right"><template #default="s">{{ $decimal.money(s.row.receivable) }}</template></el-table-column>
        <el-table-column prop="credit_limit" label="信用额度" width="130" align="right"><template #default="s">{{ $decimal.money(s.row.credit_limit) }}</template></el-table-column>
        <el-table-column label="状态" width="100" align="center">
          <template #default="s"><el-tag :type="s.row.over?'danger':'success'" size="small">{{ s.row.over?'超额':'正常' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="center">
          <template #default="s"><el-button size="small" @click="editCredit(s.row)">设额度</el-button></template>
        </el-table-column>
      </biz-list>
    </el-tab-pane>
    <!-- 阶梯价 -->
    <el-tab-pane v-if="canTier" lazy label="阶梯价" name="tier">
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px">
        <span>产品</span>
        <el-select-v2 :model-value="tierPid" filterable clearable placeholder="选择产品" style="width:260px" :disabled="!!tierSaving"
                      @update:model-value="selectTier" :options="tierOptions"/>
        <span>起始数量</span><el-input v-model="tierQty" aria-label="起始数量" inputmode="decimal" class="decimal-field" :disabled="!tierReady" style="width:128px"/>
        <span>单价</span><el-input v-model="tierPrice" aria-label="阶梯单价" inputmode="decimal" class="decimal-field" :disabled="!tierReady" style="width:140px"/>
        <el-button type="primary" :loading="tierSaving==='save'" :disabled="!tierReady || !tierQty.trim() || !tierPrice.trim()" @click="changeTier()">保存阶梯</el-button>
        <span v-if="tierReview" class="vb-tip">预设售价 {{ $decimal.money(tierReview.price_sale) }}</span>
      </div>
      <el-alert v-if="tierNotice" type="warning" :title="tierNotice" :closable="false" show-icon style="margin-bottom:8px"/>
      <biz-list :rows="tierReview?.rows || []" max-height="410"
                :empty-text="tierLoading ? '正在查询' : tierNotice ? '待核对' : tierPid ? '暂无阶梯价' : '未选择产品'">
        <el-table-column prop="code" label="产品编码" width="135"/>
        <el-table-column prop="name" label="产品名称" min-width="150"/>
        <el-table-column prop="min_qty" label="起始数量" width="160" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="price" label="单价" width="160" align="right"><template #default="s">{{ $decimal.money(s.row.price) }}</template></el-table-column>
        <el-table-column label="操作" width="90" align="center">
          <template #default="s"><el-button type="danger" link :disabled="!tierReady" :loading="tierSaving===s.row.id" @click="changeTier(s.row)">删除</el-button></template>
        </el-table-column>
      </biz-list>
    </el-tab-pane>
    <!-- 批次台账 -->
    <el-tab-pane v-if="canCost" lazy label="批次台账" name="batch">
      <el-alert v-if="batchError" :title="batchError" type="warning" :closable="false" show-icon/>
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px">
        <span>仅看有剩余</span><el-switch v-model="batchOnlyRemain" @change="loadBatches"/>
        <el-button :icon="Refresh" @click="loadBatches">刷新</el-button>
        <span v-if="!batchError && !batchLoading" class="vb-tip">{{batches.length===500 ? '最近 500 批' : '共 '+batches.length+' 批'}}</span>
      </div>
      <biz-list :rows="batches" max-height="440" :empty-text="batchLoading ? '正在查询' : batchError ? '待核对' : '暂无批次'">
        <el-table-column prop="batchno" label="批次号" width="200"/>
        <el-table-column prop="code" label="编码" width="100"/>
        <el-table-column prop="name" label="名称" min-width="140"/>
        <el-table-column prop="warehouse" label="仓库" width="90"/>
        <el-table-column prop="qty_in" label="入库量" width="90" align="right" :formatter="$decimal.column"/>
        <el-table-column prop="qty_remain" label="剩余量" width="90" align="right"><template #default="s"><span :style="{color: s.row.qty_remain>0?'#2fa353':'#909399'}">{{s.row.qty_remain}}</span></template></el-table-column>
        <el-table-column prop="price" label="单价" width="90" align="right"><template #default="s">{{$decimal.money(s.row.price)}}</template></el-table-column>
        <el-table-column prop="mdate" label="批次日期" width="120"/>
        <el-table-column prop="billnum" label="来源单号" width="150"/>
      </biz-list>
    </el-tab-pane>
    <!-- BOM树 -->
    <el-tab-pane v-if="canBom" lazy label="BOM树/齐套" name="bom">
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px">
        <span>成品</span>
        <el-select-v2 v-model="bomPid" filterable clearable placeholder="选择产品" style="width:240px" :options="prods" @change="clearBom"/>
        <span>计划数量</span>
        <el-input v-model="bomQty" aria-label="计划数量" inputmode="decimal" class="decimal-field" style="width:120px" @input="clearBom" @keyup.enter="loadBom"/>
        <el-button type="primary" :loading="bomLoading" :disabled="!bomPid" @click="loadBom">齐套分析</el-button>
        <span class="vb-tip">多级毛需求 · 含损耗 · 仅抵扣在用仓库存</span>
      </div>
      <el-alert v-if="bomError" type="error" :closable="false" :title="bomError"/>
      <el-alert v-else-if="bomTree && !bomTree.summary.length" type="warning" :closable="false" :title="bomTree.root+' 暂无 BOM'"/>
      <template v-else-if="bomTree">
      <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-bottom:10px">
        <el-radio-group v-model="bomView">
          <el-radio-button value="summary">材料汇总</el-radio-button>
          <el-radio-button value="details">展开明细</el-radio-button>
        </el-radio-group>
        <b>{{bomTree.root}} × {{$decimal.num(bomTree.qty)}}</b>
        <el-tag :type="bomShort ? 'danger' : 'success'">{{bomShort ? '缺料 '+bomShort+' 种' : '无缺口'}}</el-tag>
      </div>
      <biz-list :key="bomView" :rows="bomTree[bomView]" max-height="420">
        <el-table-column v-if="bomView==='details'" prop="level" label="层级" width="76" align="center"/>
        <el-table-column v-if="bomView==='details'" prop="path" label="上级路径" min-width="140" show-overflow-tooltip/>
        <el-table-column prop="code" label="编码" width="105"/>
        <el-table-column prop="name" label="名称" min-width="130"/>
        <el-table-column prop="unit" label="单位" width="65"/>
        <el-table-column v-if="bomView==='details'" prop="qty_per" label="含损单耗" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column v-else prop="occurrences" label="路径数" width="75" align="right"/>
        <el-table-column prop="total_qty" :label="bomView==='details'?'本项需求':'总需求'" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column v-if="bomView==='summary'" prop="stock" label="全仓库存" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column v-if="bomView==='summary'" prop="active_stock" label="在用仓库存" min-width="110" align="right" :formatter="$decimal.column"/>
        <el-table-column :label="bomView==='details'?'新增缺口':'总缺口'" min-width="110" align="right"><template #default="s"><span :style="{color: s.row.short>0?'#bf3c26':'#237452',fontWeight:600}">{{$decimal.num(s.row.short)}}</span></template></el-table-column>
        <el-table-column v-if="bomView==='details'" prop="substitute" label="替代料" width="100"/>
      </biz-list>
      </template>
    </el-tab-pane>
    <!-- 月结凭证 -->
    <el-tab-pane v-if="canLedger" lazy label="月结凭证" name="gl">
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px">
        <span>期间</span>
        <el-date-picker v-model="glPeriod" type="month" value-format="YYYY-MM" format="YYYY-MM" aria-label="会计期间"
          :editable="false" :clearable="false" :disabled="!!glSaving" style="width:140px" @change="loadGl"/>
        <el-button :loading="glLoading" :disabled="!!glSaving" @click="loadGl">查询</el-button>
        <el-tag v-if="gl" disable-transitions :type="gl.status==='已结账'?'success':'info'">{{gl.status}}</el-tag>
        <span v-if="gl" class="vb-tip">凭证 {{vouchers.length}} 张<span v-if="gl.closed_at"> · {{gl.closed_at}}</span></span>
        <el-button type="success" :disabled="!canClose" :loading="glSaving==='close'" @click="changeGl(false)">期末结账</el-button>
        <el-button type="warning" plain :disabled="!canReopen" :loading="glSaving==='reopen'" @click="changeGl(true)">反结账</el-button>
        <span v-if="ledger" class="vb-tip">试算: 借 {{$decimal.num(ledger.total_debit)}} / 贷 {{$decimal.num(ledger.total_credit)}} →
          <b :style="{color: ledger.balanced?'#2fa353':'#d9534f'}">{{ledger.balanced?'平衡':'不平衡'}}</b></span>
      </div>
      <el-alert v-if="glNotice" :title="glNotice" type="warning" show-icon @close="glNotice=''" style="margin-bottom:10px"/>
      <el-alert v-if="glError" :title="glError" type="error" :closable="false" style="margin-bottom:10px"/>
      <el-row :gutter="10" v-if="gl" style="margin:0;row-gap:12px">
        <el-col :xs="24" :sm="24" :lg="16">
          <div style="font-weight:600;margin-bottom:6px">本期凭证</div>
          <biz-list :rows="vouchers" max-height="400">
            <el-table-column prop="vno" label="凭证号" width="130"/>
            <el-table-column prop="vdate" label="日期" width="115"/>
            <el-table-column prop="summary" label="摘要" min-width="150"/>
            <el-table-column prop="debit_acct" label="借方科目" width="120"/>
            <el-table-column prop="credit_acct" label="贷方科目" width="120"/>
            <el-table-column prop="amount" label="金额" width="100" align="right"><template #default="s">{{$decimal.money(s.row.amount)}}</template></el-table-column>
          </biz-list>
        </el-col>
        <el-col :xs="24" :sm="24" :lg="8">
          <div style="font-weight:600;margin-bottom:6px">科目试算平衡</div>
          <biz-list :rows="ledger?ledger.rows:[]" max-height="400">
            <el-table-column prop="acct" label="科目" min-width="110"/>
            <el-table-column prop="debit" label="借方" width="100" align="right"><template #default="s">{{$decimal.money(s.row.debit)}}</template></el-table-column>
            <el-table-column prop="credit" label="贷方" width="100" align="right"><template #default="s">{{$decimal.money(s.row.credit)}}</template></el-table-column>
          </biz-list>
        </el-col>
      </el-row>
    </el-tab-pane>
    <!-- 序列号 -->
    <el-tab-pane v-if="canSerial" lazy label="序列号" name="serial">
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px;flex-wrap:wrap">
        <span>产品</span>
        <el-select-v2 v-model="snPid" filterable clearable placeholder="选择产品" style="width:220px" :options="prods"
                      :disabled="!!snSaving || !!snList.trim()" @change="loadSerials()"/>
        <span>仓库</span>
        <el-select v-model="snWid" filterable clearable placeholder="选择仓库" style="width:165px"
                   :disabled="!!snSaving || !!snList.trim()" @change="loadSerials()">
          <el-option v-for="w in snWarehouses" :key="w.id" :value="w.id" :label="w.name"/>
        </el-select>
        <el-input v-model="snList" clearable :disabled="!!snSaving || !snPid || !snWid" placeholder="序列号" style="width:260px"/>
        <el-button type="primary" :disabled="!snReady" :loading="snSaving==='in'" @click="saveSerials('in')">入库登记</el-button>
        <el-button type="warning" plain :disabled="!snReady" :loading="snSaving==='out'" @click="saveSerials('out')">出库核销</el-button>
      </div>
      <el-alert v-if="snNotice" type="warning" :title="snNotice" :closable="false" show-icon style="margin-bottom:8px"/>
      <biz-list :rows="serials" max-height="380" :empty-text="snNotice || snLoading ? '待核对' : '暂无序列号'">
        <el-table-column prop="sn" label="序列号" width="170"/>
        <el-table-column prop="code" label="编码" width="100"/>
        <el-table-column prop="name" label="名称" min-width="140"/>
        <el-table-column prop="warehouse" label="仓库" min-width="120"/>
        <el-table-column label="状态" width="90" align="center"><template #default="s"><el-tag :type="s.row.status==='在库'?'success':'info'" size="small">{{s.row.status}}</el-tag></template></el-table-column>
        <el-table-column prop="mdate_in" label="登记日期" width="110"/>
        <el-table-column prop="mdate_out" label="核销日期" width="110"/>
        <el-table-column prop="billnum_in" label="入库单" width="150"/>
        <el-table-column prop="billnum_out" label="出库单" width="150"/>
      </biz-list>
    </el-tab-pane>
  </el-tabs>
</div>`;

function mountBizCenter(bar, grid) {
  bar.innerHTML = '';
  grid.innerHTML = '<div id="vue-biz-app" style="height:100%"></div>';
  let flowRequest = 0, glRequest = 0, pendingRequest = 0, batchRequest = 0, serialRequest = 0, tierRequest = 0, bomRequest = 0;
  const modeState = () => ({ value:'', expected:'', notice:'', saving:false, request:0 });
  const app = Vue.createApp({
    template: __VUE_BIZ_TPL,
    computed: {
      canManageFlow() { return !!ME?.is_admin; },
      canCost() { return !!ME?.is_admin || (ME?.perms?.stock !== false && ME?.perms?.['menu:stock'] !== false && ME?.perms?.['menu:bizcenter'] !== false); },
      canSerial() { return this.canCost && (!!ME?.is_admin || ME?.perms?.products !== false); },
      canBom() { return this.canCost && navGuard('bom_query',true); },
      bomShort() { return this.bomTree?.summary.filter(r=>r.short>0).length || 0; },
      canTier() { return ['bizcenter','products','sale'].every(key=>navGuard(key,true)); },
      tierReady() { return !!this.tierReview?.expected && this.tierReview.pid===this.tierPid && !this.tierLoading && !this.tierSaving; },
      snReady() { return !!this.snExpected && !this.snSaving && !this.snLoading && !!this.snList.trim(); },
      canCredit() { return !!ME?.is_admin || ME?.perms?.customers !== false; },
      canLedger() { return !!ME?.is_admin || ME?.perms?.bank !== false; },
      ledger() { return this.gl?.ledger; },
      vouchers() { return this.gl?.vouchers || []; },
      glReady() { return this.canLedger && !this.glSaving && !this.glLoading && !this.glError && this.gl?.period === this.glPeriod; },
      canClose() { return this.glReady && this.gl.status === '未结账'; },
      canReopen() { return this.glReady && this.gl.status === '已结账'; }
    },
    components: {
      // 各表独立翻页，仅切分渲染数据。库存估值、试算等仍展示服务端全量合计。
      BizList: {
        inheritAttrs: false,
        props: { rows: { type: Array, default: () => [] } },
        mixins: [jxcPagedList('rows')],
        template: `<el-table ref="listTable" :data="pageRows" highlight-current-row v-bind="$attrs" border size="small"><slot/></el-table>
          ${JXC_LIST_FOOT}`
      }
    },
    data() { return { tab: 'pending', pending: [], flowType: '销售单', flowLevels: [], flowOriginal:null, flowSaving:false,
      pendingLoading:true, pendingError:'', approving:false,
      modes: {cost:modeState(), credit:modeState()}, valuation: { rows: [] }, layers: [], credit: [], batchError:'',
      prods: [], batches: [], batchOnlyRemain: false, batchLoading:false,
      bomPid:null, bomQty:'1', bomTree:null, bomLoading:false, bomError:'', bomView:'summary',
      tierOptions:[], tierPid:null, tierQty:'1', tierPrice:'', tierReview:null, tierNotice:'', tierLoading:false, tierSaving:'',
      glPeriod: jxcUI.today().slice(0,7), gl: null, glSaving: '', glLoading: false, glError: '', glNotice: '',
      snPid: null, snWid:null, snWarehouses:[], snList:'', serials:[],
      snExpected:'', snNotice:'', snUnconfirmed:false, snLoading:false, snSaving:'' }; },
    methods: {
      tabChanged(name) {
        if (name==='gl') this.loadGl();
        if (name==='pending') this.loadPending();
        if (name==='tier' && !tierRequest) this.loadTiers(true);
        this.reviewStockTab(name);
      },
      reviewStockTab(name) {
        if (name==='cost' && this.canCost) this.loadMode('cost');
        if (name==='batch') this.loadBatches();
        if (name==='serial') this.loadSerials(true,true);
        if (name==='bom' && this.bomPid && (this.bomTree || this.bomLoading || this.bomError)) this.loadBom();
      },
      refreshTab() {
        if (this.tab==='cost') return this.loadMode('cost');
        if (this.tab==='batch') return this.loadBatches();
        if (this.tab==='bom') return this.loadBom();
        if (this.tab==='gl') return this.loadGl();
        if (this.tab==='serial') return this.loadSerials(true);
        if (this.tab==='tier') return this.loadTiers(true);
        return this.loadAll();
      },
      async loadPending() {
        const id = ++pendingRequest;
        this.pending = [];
        this.pendingError = '';
        this.pendingLoading = true;
        try {
          const rows = await api('/api/approvals/pending');
          if (id === pendingRequest) this.pending = rows;
        } catch (e) {
          if (id === pendingRequest) this.pendingError = '审批待办查询失败，请刷新重试';
        } finally {
          if (id === pendingRequest) this.pendingLoading = false;
        }
      },
      async loadAll() {
        const requests = [this.loadPending(), this.loadFlow()];
        if (this.canCredit) requests.push(this.loadMode('credit'));
        await Promise.all(requests);
      },
      async approve(row) {
        if (this.approving || this.glSaving || !this.pending.includes(row)) return;
        this.approving = true;
        try {
          const { id, btype, level } = row;
          const r = await api('/api/approve/' + encodeURIComponent(row.billnum), 'POST', { id, btype, level });
          ElementPlus.ElMessage.success('审批通过' + (r.audit ? '，单据已完成' : '，待下一级'));
        }
        catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { await this.loadPending(); this.approving = false; }
      },
      async loadFlow() {
        if (!this.canManageFlow || this.flowSaving) return;
        const id = ++flowRequest;
        this.flowOriginal = null;
        this.flowLevels = [];
        try {
          const levels = await api('/api/approval_flow/' + encodeURIComponent(this.flowType));
          if (id !== flowRequest) return;
          this.flowOriginal = levels;
          this.flowLevels = levels.map(row=>({...row}));
        } catch(e) {
          if (id === flowRequest) ElementPlus.ElMessage.error('审批流程读取失败：' + e.message);
        }
      },
      addLevel() { this.flowLevels.push({ level: this.flowLevels.length + 1, approver: '' }); },
      reindex() { this.flowLevels.forEach((l,i)=>l.level=i+1); },
      async saveFlow() {
        if (!this.flowOriginal || this.flowSaving) return;
        if (this.flowOriginal.length && !this.flowLevels.length && !confirm('确定关闭' + this.flowType + '的分级审批？')) return;
        this.reindex();
        const levels = this.flowLevels.map(l=>({level:l.level, approver:(l.approver||'').trim()}));
        this.flowSaving = true;
        try {
          await api('/api/approval_flow/' + encodeURIComponent(this.flowType), 'POST', { levels, expected:this.flowOriginal });
          this.flowOriginal = levels;
          this.flowLevels = levels.map(row=>({...row}));
          ElementPlus.ElMessage.success('流程已保存(' + levels.length + '级)');
        }
        catch(e) { ElementPlus.ElMessage.error(e.message); }
        finally { this.flowSaving = false; }
      },
      async loadMode(kind, notice='') {
        const state = this.modes[kind], cost = kind === 'cost';
        if (state.saving) return;
        const id = ++state.request;
        state.value = state.expected = '';
        state.notice = notice;
        if (cost) { this.valuation = {rows:[]}; this.layers = []; }
        else this.credit = [];
        try {
          // 计价方式、金额及成本层使用同一份库存快照。
          const [review, customers] = cost ? [await api('/api/cost/valuation?review=1')] :
            await Promise.all([api('/api/credit_mode?review=1'),api('/api/customers_credit')]);
          if (id !== state.request) return;
          const value = cost ? review.method : review.mode;
          if (!review.expected || !(cost ? ['moving','fifo'] : ['off','warn','block']).includes(value) ||
              !(cost ? Array.isArray(review.rows) && Array.isArray(review.layers) && review.total != null : Array.isArray(customers))) {
            throw new Error('返回数据不完整');
          }
          if (cost) { this.valuation = review; this.layers = review.layers; }
          else this.credit = customers;
          state.value = value;
          state.expected = review.expected;
        } catch (e) {
          if (id === state.request) state.notice = notice + '当前设置未确认，请刷新核对：' + e.message;
        }
      },
      async saveMode(kind, value) {
        const state = this.modes[kind], cost = kind === 'cost';
        if (!state.expected || state.saving || state.value === value) return;
        const expected = state.expected;
        state.saving = true;
        if (cost) { state.expected = ''; this.valuation = {rows:[]}; this.layers = []; }
        let notice = '';
        try {
          const body = cost ? {method:value} : {mode:value};
          const result = await api(cost ? '/api/cost_method' : '/api/credit_mode','POST',{...body,expected});
          if (result?.ok !== 1) throw new Error('未收到有效回执');
          ElementPlus.ElMessage.success(cost ? '计价方式已更新' : '信用模式已更新');
        } catch (e) {
          notice = e instanceof TypeError || e instanceof SyntaxError || e.message === '未收到有效回执'
            ? '保存结果未确认，请核对当前设置。' : e.message + '。';
        } finally {
          state.saving = false;
          await this.loadMode(kind, notice);
        }
      },
      selectTier(pid) {
        if (this.tierSaving || pid===this.tierPid) return;
        if ((this.tierPrice.trim() || this.tierQty!=='1') && !confirm('放弃当前产品未保存的阶梯价？')) return;
        this.tierPid = pid;
        this.tierQty = '1';
        this.tierPrice = '';
        this.loadTiers();
      },
      async loadTiers(refresh=false) {
        if (!this.canTier || this.tierSaving) return;
        const id = ++tierRequest, pid = this.tierPid;
        this.tierReview = null;
        this.tierLoading = true;
        this.tierNotice = '';
        try {
          if (refresh) {
            const products = await api('/api/products?for_bill=1');
            if (id!==tierRequest) return;
            this.tierOptions = Vue.markRaw(products.map(p=>({value:p.id,label:p.code+' '+p.name})));
          }
          if (!pid) return;
          const review = await api('/api/price_tiers?pid='+pid+'&review=1');
          if (id!==tierRequest || pid!==this.tierPid) return;
          if (review?.pid!==pid || !review.expected || !Array.isArray(review.rows) ||
              review.rows.some(row=>row.pid!==pid) ||
              !this.tierOptions.some(p=>p.value===pid && p.label===review.code+' '+review.name)) {
            throw new Error('产品或价目不一致，请刷新后核对');
          }
          this.tierReview = review;
        } catch(e) {
          if (id===tierRequest) this.tierNotice = '阶梯价未确认：' + e.message;
        } finally {
          if (id===tierRequest) this.tierLoading = false;
        }
      },
      async changeTier(row) {
        if (!this.tierReady) return;
        const review = this.tierReview;
        if (row && !review.rows.includes(row)) return;
        if (!row && (!this.tierQty.trim() || !this.tierPrice.trim())) return;
        const action = row ? '删除' : '保存';
        let submitted = false;
        this.tierSaving = row ? row.id : 'save';
        try {
          const qty = row ? row.min_qty : jxcUI.atLeast(this.tierQty,0.0000000001);
          const price = row ? row.price : jxcUI.atLeast(this.tierPrice,0);
          const matches = review.rows.filter(r=>r.min_qty===qty);
          if (row || matches.length || price===0) {
            const item = review.code+' '+review.name+'，起始数量 '+jxcUI.num(qty);
            const old = matches.map(r=>jxcUI.money(r.price)).join('、');
            const note = row ? '，删除单价 '+jxcUI.money(price)+' 元的记录' :
              (old ? '，原价 '+old+' 元，整档改为 ' : '，新增单价 ')+jxcUI.money(price)+' 元';
            await ElementPlus.ElMessageBox.confirm(item+note+'？', '确认'+action+'阶梯价', {
              type:'warning', confirmButtonText:'确认'+action, cancelButtonText:'取消'
            });
          }
          if (review!==this.tierReview || review.pid!==this.tierPid) return;
          submitted = true;
          const result = row ? await api('/api/price_tiers/'+row.id,'DELETE',null,review.expected) :
            await api('/api/price_tiers','POST',{pid:review.pid,min_qty:qty,price},review.expected);
          if (result?.ok!==1) throw new Error('未收到有效回执');
          if (!row) { this.tierQty = '1'; this.tierPrice = ''; }
          ElementPlus.ElMessage.success('阶梯价已'+action);
        } catch(e) {
          if (submitted) {
            this.tierReview = null;
            this.tierNotice = e.uncertain || e.message==='未收到有效回执' ?
              action+'结果未确认，请刷新并核对阶梯价。' : e.message;
          } else if (e instanceof Error) ElementPlus.ElMessage.error(e.message);
          return;
        } finally {
          this.tierSaving = '';
        }
        await this.loadTiers();
      },
      async loadBatches() {
        const id = ++batchRequest;
        this.batches = [];
        this.batchError = '';
        this.batchLoading = this.canCost;
        if (!this.canCost) return;
        try {
          const rows = await api('/api/batches?only_remain=' + (this.batchOnlyRemain?1:0));
          if (!Array.isArray(rows)) throw new Error('返回数据不完整');
          if (id === batchRequest) this.batches = rows;
        } catch (e) {
          if (id === batchRequest) this.batchError = '批次台账查询失败：' + e.message;
        } finally {
          if (id === batchRequest) this.batchLoading = false;
        }
      },
      clearBom() {
        ++bomRequest;
        this.bomTree=null;
        this.bomError='';
        this.bomLoading=false;
      },
      async loadBom() {
        if (!this.canBom) return;
        this.clearBom();
        const id=bomRequest;
        if (!this.bomPid) { this.bomError='请选择成品'; return; }
        try {
          const qty=jxcAmount.check(this.bomQty);
          if (qty<=0) throw new Error('计划数量必须大于零');
          this.bomLoading=true;
          const tree=await api('/api/bom_tree/'+this.bomPid+'?qty='+encodeURIComponent(qty)+'&depth=32');
          if (id!==bomRequest) return;
          if (tree.qty!==qty || !Array.isArray(tree.summary) || !Array.isArray(tree.details)) throw new Error('未能核对齐套结果，请重新查询');
          if (tree.summary.some(r=>!Number.isFinite(r.active_stock))) throw new Error('在用仓库存不完整，请核对服务版本并重新查询');
          this.bomView='summary';
          this.bomTree=Vue.markRaw(tree);
        } catch(e) {
          if (id===bomRequest) this.bomError=e.message;
        } finally {
          if (id===bomRequest) this.bomLoading=false;
        }
      },
      async loadGl() {
        if (!this.canLedger || this.glSaving) return;
        const id = ++glRequest, period = this.glPeriod;
        this.gl = null;
        this.glError = '';
        this.glNotice = '';
        this.glLoading = true;
        try {
          const review = await api('/api/periods/' + encodeURIComponent(period));
          if (id !== glRequest || period !== this.glPeriod) return;
          if (review?.period !== period || !review.expected || !review.ledger || !Array.isArray(review.vouchers)) {
            throw new Error('期间数据不完整，请重新查询');
          }
          this.gl = review;
          if (review.status === '未结账' && review.vouchers.length) {
            this.glError = '未结账期间已有凭证，已暂停结账。请核对原凭证。';
          }
        } catch (e) {
          if (id === glRequest && period === this.glPeriod) {
            const reason = e instanceof TypeError ? '连接中断，请重新查询' : e.message;
            this.glError = period + ' 月结查询失败：' + reason;
          }
        } finally {
          if (id === glRequest) this.glLoading = false;
        }
      },
      async changeGl(reopen) {
        if (reopen ? !this.canReopen : !this.canClose) return;
        const {period, expected, vouchers} = this.gl;
        const action = reopen ? '反结账' : '期末结账';
        const note = reopen ? '将撤销本期 ' + vouchers.length + ' 张凭证，解锁本期单据。'
                            : '将按已入账业务生成凭证，锁定本期单据。';
        this.glSaving = reopen ? 'reopen' : 'close';
        this.glNotice = '';
        let submitted = false, notice = '';
        try {
          await ElementPlus.ElMessageBox.confirm(period + ' ' + note, '确认' + action, {
            type: 'warning', confirmButtonText: '确认' + action, cancelButtonText: '取消'
          });
          if (period !== this.glPeriod || expected !== this.gl?.expected) return;
          submitted = true;
          const r = await api((reopen ? '/api/period_reopen/' : '/api/month_close/') + period, 'POST', {expected});
          if (r?.ok !== 1) throw new Error('未收到有效回执');
          ElementPlus.ElMessage.success(period + (reopen ? ' 已反结账' : ' 已结账，生成凭证 ' + r.vouchers + ' 张'));
        } catch (e) {
          if (submitted) {
            const reason = e instanceof TypeError || e instanceof SyntaxError || e.message === '未收到有效回执'
              ? '未收到有效回执，请核对最新期间状态' : e.message;
            notice = period + ' ' + action + '：' + reason;
          }
        } finally {
          this.glSaving = '';
          if (submitted) {
            if (this.tab === 'pending') this.loadPending();
            await this.loadGl();
            if (period === this.glPeriod) this.glNotice = notice;
          }
        }
      },
      async loadSerials(refresh=false,returning=false) {
        if (!this.canSerial || this.snSaving) return;
        const id = ++serialRequest, prior = this.snExpected;
        const draft = returning && !!this.snList.trim();
        this.snLoading = true;
        this.snExpected = this.snNotice = '';
        this.serials = [];
        try {
          if (refresh) {
            const [products, warehouses] = await Promise.all([api('/api/products?for_bill=1'),api('/api/warehouses')]);
            if (id !== serialRequest) return;
            this.setProducts(products);
            this.snWarehouses = warehouses.filter(w=>!w.stop);
            if (this.snWid && !this.snWarehouses.some(w=>w.id===this.snWid) ||
                this.snPid && !this.prods.some(p=>p.value===this.snPid)) {
              throw new Error('产品或仓库不可用，请重新选择');
            }
          }
          const params = new URLSearchParams();
          if (this.snPid) params.set('pid',this.snPid);
          if (this.snWid) params.set('wid',this.snWid);
          const review = this.snPid && this.snWid;
          if (review) params.set('review','1');
          const result = await api('/api/serials?' + params);
          if (id !== serialRequest) return;
          const rows = review ? result.rows : result;
          if (!Array.isArray(rows) || (review && !result.expected)) throw new Error('返回数据不完整');
          this.serials = rows;
          // 自动回查不能把旧草稿绑定到新商品、仓库、账号或账套，也不能代替人工确认丢失的回执。
          if (draft && this.snList.trim() && (this.snUnconfirmed || prior!==result.expected)) {
            this.snNotice = this.snUnconfirmed ? '处理结果未确认，请刷新并核对序列号台账。' :
              '草稿已保留，请刷新后核对产品、仓库和序列号。';
            return;
          }
          this.snUnconfirmed = false;
          this.snExpected = review ? result.expected : '';
        } catch(e) {
          if (id === serialRequest) this.snNotice = '序列号查询失败：' + e.message;
        } finally {
          if (id === serialRequest) this.snLoading = false;
        }
      },
      parseSns() { return this.snList.split(/[,，\s]+/).map(x=>x.trim()).filter(Boolean); },
      async saveSerials(action) {
        if (!this.snReady) return;
        const sns = this.parseSns();
        if (!sns.length || new Set(sns).size !== sns.length) return ElementPlus.ElMessage.warning('序列号不能为空或重复');
        const data = {pid:this.snPid, wid:this.snWid, sns, expected:this.snExpected};
        this.snSaving = action;
        this.serials = [];
        this.snExpected = this.snNotice = '';
        try {
          const result = await api('/api/serials/'+action,'POST',data);
          if (result?.ok !== sns.length) throw new Error('未收到有效回执');
          ElementPlus.ElMessage.success((action==='in' ? '已登记 ' : '已核销 ') + sns.length + ' 个序列号');
          this.snList = '';
        } catch(e) {
          this.snUnconfirmed = e instanceof TypeError || e instanceof SyntaxError || e.message === '未收到有效回执';
          this.snNotice = this.snUnconfirmed
            ? '处理结果未确认，请刷新并核对序列号台账。' : e.message + '，请刷新后核对。';
          return;
        } finally {
          this.snSaving = '';
        }
        await this.loadSerials();
      },
      setProducts(products) {
        this.prods = Vue.markRaw(products.map(p => Object.freeze({ value:p.id, label:p.code+' '+p.name })));
      },
      async editCredit(row) {
        try {
          const { value } = await ElementPlus.ElMessageBox.prompt('设置 [' + row.name + '] 信用额度 (0=不限)', '信用额度', { inputValue: String(row.credit_limit||0) });
          await api('/api/customer_credit/' + row.id, 'POST', { credit_limit: jxcAmount.check(value) });
          ElementPlus.ElMessage.success('已保存'); this.loadMode('credit');
        } catch(e) { if (e instanceof Error) ElementPlus.ElMessage.error(e.message); }
      }
    },
    async mounted() {
      if (ME?.is_admin || ME?.perms?.products !== false) {
        const products = await api('/api/products?for_bill=1').catch(()=>[]);
        if (!serialRequest) this.setProducts(products);
      }
      await this.loadAll();
    }
  });
  app.config.globalProperties.$decimal = jxcUI;
  app.use(ElementPlus);
  const vm = app.mount('#vue-biz-app');
  if (window.frameElement) document.addEventListener('jxc-pane-show',()=>vm.reviewStockTab(vm.tab));
  window.__BIZ_VM = vm;
  status('业务增强中心 (审批/成本/信用)');
}
async function bizCenterPage(bar, grid) { return mountBizCenter(bar, grid); }
