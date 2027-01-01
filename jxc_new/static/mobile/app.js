/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md. */
const {createApp,h} = Vue
// Multiple lines can share the same product. Never put UI keys into a saved document.
const lineKeys = new WeakMap()
function lineKey(row){
  if(!lineKeys.has(row))lineKeys.set(row,Symbol())
  return lineKeys.get(row)
}
const requestId = () => Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('')
const app = createApp({
  data:()=>({
    groups,docs,money,qty,amount,dateOf,partner,actionLabels,lineTotal,sumRows,
    tabs:[['home','工作台','Grid'],['tasks','待办','Checked'],['new','开单','CirclePlus'],['me','我的','User']],
    username:'',password:'',showPassword:false,token:sessionStorage.getItem('jxc.mobile') || '',
    user:null, route:{view:'home'}, trail:[], rows:[], queue:[], detail:null, opts:{}, f:{}, filters:{},
    loading:false, busy:false, error:'', note:'', modal:null, limit:40, products:[], searching:false,
    tick:0, searchId:0, taskFilter:'', uncertain:false, reviewNotice:'', currentLines:{}
  }),
  computed:{
    view(){return this.route.view},
    postedInventory(){return ['transfer','check'].includes(this.d.key)},
    directMisc(){return this.d.type==='misc' && !this.reviewedMisc},
    stockReview(){return this.reviewedMisc || this.postedInventory},
    recheckReview(){return this.d.type==='production' || this.d.type==='bill' || this.stockReview},
    recheckRecords(){return this.d.type==='order' || this.recheckReview || this.directMisc},
    recheckDraft(){return this.view==='form' && this.recheckRecords},
    lockedInvoice(){return this.d?.type==='invoice' && this.uncertain},
    lockedDraft(){return this.recheckDraft && this.uncertain},
    detailNotice(){
      if(this.view!=='detail' || !this.head.num)return ''
      if(this.note==='已核实原单 · '+this.head.num)return '已核实原单'
      if(this.d.type==='order' && this.note==='已保存 · '+this.head.num)return '已保存'
      return ''
    },
    saleBatchGroups(){
      const products = new Map()
      for(const m of this.detail?.batch_moves || []){
        if(!products.has(m.pid)) products.set(m.pid,{...m,batches:[]})
        products.get(m.pid).batches.push(m)
      }
      return [...products.values()]
    },
    d(){return docs[this.route.key] || {}},
    title(){
      return ({home:'进销存',tasks:'我的待办',me:'我的',new:'新建单据',list:this.d.label,
        detail:this.d.label,statement:'往来对账单',form:(this.route.edit?'修改':'新建')+this.d.label})[this.view]
    },
    rights(){return this.user?.rights || {}},
    sections(){
      const words = (this.route.menuQuery || '').trim().toLowerCase().split(/\s+/)
      return groups.map(([name,color,entries])=>({name,color,items:entries.map(([k])=>docs[k])
        .filter(d=>this.view==='new' ? this.can(d.key,'write') : this.rights[d.key])
        .filter(d=>words.every(w=>(name+d.label).toLowerCase().includes(w)))})).filter(g=>g.items.length)
    },
    tasks(){return (this.user?.tasks || []).filter(t=>!this.taskFilter || t.key===this.taskFilter)},
    productionGroups(){
      const keys=['prod_out','prod_in'].filter(k=>this.can(k))
      return [false,true].map(mine=>({
        mine, label:mine?'我制单的待审单据':'待我审核',
        items:keys.filter(k=>mine || this.user.production?.[k]?.audit)
          .map(key=>({key,count:this.queue.find(r=>r.key===key && !!r.mine===mine)?.count || 0}))
      })).filter(group=>group.items.length)
    },
    sharedQueue(){return this.queue.filter(r=>docs[r.key]?.type!=='production')},
    productionTask(){return this.d.type==='production' && (this.route.pending || this.route.mine)},
    exactNum(){
      const num=(this.filters.q || '').trim().toUpperCase()
      return this.d.type==='production' && /^SC[QLR][0-9]{11,}$/.test(num)?num:''
    },
    acrossDates(){return this.d.type==='production' && (this.productionTask || this.exactNum || this.filters.status==='待审核')},
    shortList(){return ['prod_out','stock','purchase','sale','prod_in','check','shoukuan','fukuan'].filter(k=>this.rights[k]).slice(0,4)},
    receivers(){return (this.opts.staff || []).filter(s=>s.dept_id===this.f.dept)},
    statusList(){
      const states=new Set(this.rows.map(r=>stateOf(this.d,r)).filter(Boolean))
      if((['order','bill'].includes(this.d.type) || this.stockReview || this.directMisc) && this.filters.status)states.add(this.filters.status)
      return [...states]
    },
    warehouseList(){return [...new Set(this.rows.map(r=>r.warehouse).filter(Boolean))]},
    results(){
      const {q,from,to,status,wh} = this.filters
      return this.rows.filter(r=>{
        if (status && stateOf(this.d,r)!==status || wh && wh!==r.warehouse) return false
        if (!this.acrossDates && this.d.type!=='summary' && (from && dateOf(r)<from || to && dateOf(r)>to)) return false
        return !q || Object.values(r).some(x=>String(x ?? '').toLowerCase().includes(q.toLowerCase()))
      })
    },
    visibleRows(){return this.results.slice(0,this.limit).map(r=>({r,text:rowText(this.d,r),status:stateOf(this.d,r)}))},
    total(){try {return amount({...this.f,total:sumRows(this.f.items || [])})} catch {return NaN}},
    head(){return this.detail?.head || {}},
    state(){return stateOf(this.d,this.head)},
    reviewedMisc(){return ['misc_in','misc_out'].includes(this.d?.key)},
    inventoryVersion(){
      const expected=this.route.edit?this.f.expected:this.head.expected
      return (this.d.type==='production' || this.stockReview) && typeof expected==='string' &&
        /^[0-9a-f]{64}$/.test(expected)?expected:''
    },
    billReview(){
      const r=this.detail?.review
      const action={'待审核':'audit','审批中':'recall'}[this.state]
      return action && r?.action===action && r.status===(action==='audit'?'已审核':'待审核') &&
        /^[0-9a-f]{64}$/.test(r.expected) ? r : null
    },
    billDelete(){
      const expected=this.detail?.changes?.delete
      return typeof expected==='string' && /^[0-9a-f]{64}$/.test(expected) ? expected : ''
    },
    actions(){
      const {key,type,review} = this.d, r=this.head
      if (!this.detail || this.view!=='detail' || this.directMisc) return []
      const out=[]
      if (type==='bill' && this.state==='已审核' && this.can(this.summaryKey)) out.push(['balance','查看往来'])
      if (review && r.period_closed) return out
      if (type==='production') {
        if (!this.can(key) || r.mobile_posted || !this.inventoryVersion) return out
        const permitted = action => Array.isArray(r.actions) && r.actions.includes(action)
        if (this.state==='待审核' && r.unposted===true && permitted('edit')) out.push(['edit','修改'])
        if (this.state==='待审核' && permitted('audit')) out.push(['audit','确认审核'])
        if (this.state==='待审核' && r.unposted===true && this.user.delete_impact?.[key] && permitted('delete'))
          out.push(['delete','删除单据'])
        if (this.state==='已审核' && permitted('reverse')) out.push(['reverse','反审核'])
        return out
      }
      if (this.stockReview) {
        if (!this.inventoryVersion || !this.can(key) || !this.can(key,'write') || this.state!=='待审核' ||
            r.audit!=='待审核' || r.stock_applied!==(this.postedInventory?1:0) || !Array.isArray(r.actions)) return out
        if (r.actions.includes('audit')) out.push(['audit','确认审核'])
        if (this.user.delete_impact?.[key] && r.actions.includes('delete')) out.push(['delete','删除单据'])
        return out
      }
      if (this.detail.step) out.push(['approve',`第 ${this.detail.step.level} 级审批通过`])
      if (this.can(key,'write')) {
        if (type==='order' && ['待下单','待出库','待入库'].includes(this.state) && this.can(this.target,'write'))
          out.push(['convert',this.target==='sale'?'转销售出库':'转采购入库'])
        if (review && this.state==='待审核' && !r.mobile_posted && (type!=='bill' || this.billReview?.action==='audit'))
          out.push(['audit',type==='bill'?'提交审核':'确认审核'])
        if (this.user.delete_impact?.[key] && this.can(key) && r.audit==='待审核' && this.state==='待审核' &&
            !r.mobile_posted && (type!=='bill' || this.billDelete)) out.push(['delete','删除单据'])
        if (type==='bill' && this.billReview?.action==='recall') out.push(['recall','撤回审批'])
      }
      return out
    },
    target(){return this.d.key==='purchase_order'?'purchase':'sale'},
    summaryKey(){return this.d.party==='supplier'?'s_sum':'c_sum'},
    settleKey(){return this.d.party==='supplier'?'fukuan':'shoukuan'},
    invoiceKey(){return this.d.party==='supplier'?'s_inv':'c_inv'},
    info(){
      const r=this.head, d=this.d, party=partner(r) || (this.reviewedMisc && r.reason)
      const reason=this.reviewedMisc && r.reason===party?'':r.reason
      const auditor=this.stockReview?miscAuditLabel(r,this.detail?.logs):'审核人'
      return [['日期',dateOf(r) || r.makedate], [d.partnerLabel,this.directMisc && party===reason?'':party],
        ['业务原因',this.directMisc && reason],['名称',r.name],['编码',r.code],
        ['条码',r.barcode],['规格',r.spec],['单位',r.unit],['联系人',r.person],['电话',r.mobile || r.phone],['地址',r.address],
        ['材料领用计划',r.plan_num],
        ['仓库',d.key!=='transfer' && (r.warehouse || r.wid_name || this.user?.warehouses?.[r.wid] || (r.wid && `仓库 ${r.wid}`))],
        ['调出仓',r.wname_from],['调入仓',r.wname_to],['部门',r.dept],['领料人',r.receiver],
        ['资金账户',r.account],['转入账户',r.account_to],['收付方式',r.way],
        ['发票号码',r.invoicenum],['关联单号',r.billnum],['类别',r.category || r.sort],[d.key==='transfer'?'经手人':'经办人',r.keyman],
        ['制单人',r.operator],[auditor,auditor && r.auditor],
        ['运费',r.freight?money(r.freight):''],['杂费',r.misc_fee?money(r.misc_fee):''],
        ['优惠',r.discount?money(r.discount):''],['随单收付',r.paid?money(r.paid):''],['备注',r.memo || (!this.directMisc && reason) || r.memo1]
      ].filter(([,val])=>val)
    },
    choices(){
      if (!this.modal) return []
      if (this.modal.pick==='products') return this.products
      return (this.opts[this.modal.pick] || []).filter(x=>x.name.toLowerCase().includes(this.modal.q.toLowerCase())).slice(0,100)
    }
  },
  methods:{
    lineKey,
    lineProps(row,group='items'){
      const key=lineKey(row)
      const select=()=>{this.currentLines[group]=key}
      return {'aria-current':this.currentLines[group]===key?'true':null,
        tabindex:this.view==='form'?null:0,onClick:select,onFocusin:select}
    },
    removeLine(i){
      if(this.currentLines.items===lineKey(this.f.items[i]))delete this.currentLines.items
      this.f.items.splice(i,1)
    },
    recordKey(row){
      if(this.view==='tasks')return row.key+':'+row.num
      if(this.d.type==='stock')return row.pid+':'+row.wid
      if(this.d.type==='summary')return row.partner
      // A movement number can cover multiple products or batches.
      return row.num ?? row.id
    },
    openRecord(key,row){
      this.route.current=this.recordKey(row)
      this.show(key,row)
    },
    can(k,verb='read'){return !!this.rights[k]?.[verb]},
    flash(text){clearTimeout(this.timer);this.note=text;this.timer=setTimeout(()=>this.note='',3000)},
    clear(){
      sessionStorage.removeItem('jxc.mobile')
      this.token=''; this.user=null; this.password=''; this.tick++; this.modal=null
      this.trail=[]; this.route={view:'home'}; this.detail=null; this.rows=[]; this.queue=[]; this.opts={}; this.f={}; this.products=[]
      this.error='';this.note='';this.loading=false;this.taskFilter='';this.uncertain=false;this.currentLines={}
    },
    async api(path,method='GET',body,expected){
      const headers={'X-JXC-Client':'mobile-web'}
      if (expected) headers['X-JXC-Expected']=expected
      if (this.token) headers.Authorization='Bearer '+this.token
      if (body) headers['Content-Type']='application/json'
      const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),30000)
      let res,data
      try {
        res=await fetch('/api/'+path,{method,headers,body:body?JSON.stringify(body):undefined,
          cache:'no-store',signal:controller.signal})
        data=await res.json()
      } catch {
        if (method!=='GET' && !['login','logout','changepassword'].includes(path)) this.uncertain=true
        throw new Error(method!=='GET' && this.uncertain?'未收到提交结果，请先查询原单或流水，避免重复提交。':'连接失败，请检查网络后重试')
      } finally {clearTimeout(timeout)}
      if (res.status===401) {this.clear(); this.error='登录已过期，请重新登录'; throw new Error(this.error)}
      if (!res.ok) {
        if((res.status>=500 || res.status===408) && method!=='GET' && !['login','logout','changepassword'].includes(path))this.uncertain=true
        const error=new Error(method!=='GET' && this.uncertain?'请先查询原单或流水，避免重复提交。':typeof data.detail==='string'?data.detail:'提交内容有误，请核对后重试')
        if(expected && [403,404,409].includes(res.status))error.stale=true
        if(res.status===409)error.duplicate=res.headers.get('X-JXC-Duplicate')
        throw error
      }
      return data
    },
    async login(){
      if(this.busy) return
      this.busy=true;this.error=''
      try{
        const {token}=await this.api('login','POST',{username:this.username.trim(),password:this.password})
        this.password='';this.showPassword=false;this.token=token;sessionStorage.setItem('jxc.mobile',token)
        await this.load()
      }catch(e){this.error=e.message}finally{this.busy=false}
    },
    async changePassword(event){
      if (this.busy) return
      const form=event.currentTarget, values=new FormData(form)
      if(values.get('next')!==values.get('confirm')) {this.flash('两次新密码不一致');return}
      this.busy=true
      try{
        await this.api('changepassword','POST',{old:values.get('old'),new:values.get('next')})
        form.reset();this.clear();this.flash('密码已修改，请重新登录')
      }catch(e){this.flash(e.message)}finally{this.busy=false}
    },
    async logout(){
      this.busy=true
      try{await this.api('logout','POST');this.clear()}
      catch{this.clear();this.flash('服务未响应，本机已退出')}
      finally{this.busy=false}
    },
    tab(view){
      if(this.busy) return
      this.trail=[];this.taskFilter='';this.route={view};this.load()
    },
    go(next,replace=false){
      if(!replace) {
        this.trail.push({...this.route,filters:{...this.filters},scroll:window.scrollY,limit:this.limit})
        history.pushState({mobile:true},'')
      }
      this.route=next;this.load()
    },
    back(){
      if(this.busy) return
      if(this.modal){this.close();return}
      if(this.view==='form' && !confirm('离开后未保存的内容将丢失，确定离开？')) return
      this.previous()
    },
    previous(){
      const last=this.trail[this.trail.length-1]
      // A draft may keep its create permission after losing access to the list.
      if(this.view==='form' && (this.d.type==='bill' || this.stockReview || this.directMisc) && last?.view==='list' &&
          last.key===this.d.key && !this.can(last.key))this.trail.pop()
      this.route=this.trail.pop() || {view:'home'}
      this.load()
    },
    open(k){
      if(this.view==='new' || !this.can(k)) this.form(k)
      else this.go({view:'list',key:k})
    },
    form(key,seed={}){this.go({view:'form',key,seed})},
    show(key,row,replace=false){
      if(docs[key].type==='summary'){
        if(this.can(key,'statement')) this.go({view:'statement',key,row,from:this.filters.from,to:this.filters.to})
        else this.flash('当前账号仅可查看汇总')
      }else this.go({view:'detail',key,row},replace)
    },
    refresh(){
      if(this.recheckRecords && this.view==='list' && !this.loading && !this.error){
        Object.assign(this.route,{filters:{...this.filters},limit:this.limit,scroll:window.scrollY})
      }
      return this.load()
    },
    checkProductionDetail(doc,num,label){
      const head=doc?.head
      // Production lines normally omit the document number. Reject any explicit mismatch.
      if(typeof num!=='string' || !num.trim() || head?.num!==num || ('ptype' in head && head.ptype!==label) ||
        !Array.isArray(doc.items) || !doc.items.length || doc.items.some(line=>
          !line || typeof line!=='object' || Array.isArray(line) || ('num' in line && line.num!==num)))
        throw new Error('原单明细不匹配，请重新查询')
    },
    checkDraftOptions(opts,head){
      const {key,type}=this.d, f=this.f, issue=key==='prod_out'
      const required=type==='production'?['departments','plans',...(issue?['staff']:[])]:
        key==='scrt'?['plans']:this.d.party?['partners']:[]
      if(!['warehouses',...required].every(k=>Array.isArray(opts?.[k])))
        throw new Error('开单资料不完整，请重试')
      if(this.d.party && f.partner && !opts.partners.some(p=>p?.name===f.partner))
        throw new Error(`原${this.d.partnerLabel}已不可用，草稿已隐藏。`)
      if(f.wid && !opts.warehouses.some(w=>w?.id===f.wid))
        throw new Error('原仓库已不可用，草稿已隐藏。')
      if(key==='transfer' && f.wid_to && !opts.warehouses.some(w=>w?.id===f.wid_to))
        throw new Error('原调入仓库已不可用，草稿已隐藏。')
      if(key==='transfer' && f.keyman && opts.transfer_keyman!==true)
        throw new Error('当前服务不支持调拨经手人，草稿已保留。')
      if((type==='production' || key==='scrt') && f.plan_num){
        const current=opts.plans.find(p=>p?.num===f.plan_num)
        const previous=this.opts.plans?.find(p=>p?.num===f.plan_num)
        if(!current || key==='scrt' && previous && (previous.pid!==current.pid || previous.wid!==current.wid))
          throw new Error('原领用计划已不可用，草稿已隐藏。')
      }
      if(type==='production'){
        const department=x=>x?.[issue?'id':'name']===f.dept
        const previous=this.opts.departments?.find(department)
        const current=opts.departments.find(department)
        if(f.dept && (!current || previous && (current.id!==previous.id || current.name!==previous.name)))
          throw new Error('原部门已不可用，草稿已隐藏。')
        // Only the original receiver on the original department may be historical.
        if(issue && f.receiver && !(head?.receiver===f.receiver && head.dept===current?.name)){
          const roster=opts.staff.filter(s=>s.dept_id===f.dept)
          if((roster.length || this.receivers.length) && !roster.some(s=>s.name===f.receiver))
            throw new Error('原领料人已不可用，草稿已隐藏。')
        }
      }
      if(!this.can('stock'))for(const item of f.items)delete item.available
    },
    async load(notice=''){
      if(!this.token) return
      this.reviewNotice=typeof notice==='string'?notice:''
      const seq=++this.tick, route=this.route, {view,key,row={},seed={}}=route,d=docs[key]
      const recheckForm=this.recheckDraft
      const keepDraft=recheckForm && route.recordOwner!=null
      if(keepDraft && !this.loading && !this.error)route.scroll=window.scrollY
      if(view==='form')this.note=''
      this.close()
      // A resumed draft keeps its line identities and any unresolved save, even across failed reads.
      if(!keepDraft){
        this.currentLines={};this.f={};this.opts={}
        this.uncertain=view==='detail' && (d.type==='order' && route.checkConversion===true ||
          this.recheckReview && route.checkReview===true)
      }
      this.error='';this.loading=true;this.detail=null;this.rows=[]
      this.limit=route.limit || 40;this.filters={q:'',from:'',to:'',wh:'',status:'',...route.filters}
      window.scrollTo(0,0)
      try{
        const user=await this.api('mobile/workspace')
        if(seq!==this.tick)return
        if(this.recheckRecords){
          const owner=route.recordOwner ?? this.user?.username
          if(typeof user?.username!=='string' || !user.username.trim() || (owner && owner!==user.username))
            throw new Error('登录账号已变化，请返回后重新进入')
          if(view!=='form')route.recordOwner=user.username
        }
        this.user=user
        if(view==='tasks'){
          const queue=await this.api('mobile/queue?include_created=1')
          if(seq===this.tick)this.queue=queue
        }
        if(!key)return
        if(!this.can(key,view==='form' && !route.edit?'write':'read')) throw new Error('当前账号没有该操作权限')
        if(view==='list'){
          let query=d.type==='production'?this.productionQuery():d.query
          const review=route.pending && d.review && d.type!=='production'
          if(review && this.stockReview && !this.can(key,'write'))return
          if(review)query+=(query.includes('?')?'&':'?')+'pending=1'
          if(['summary','moves','misc','transfer','check'].includes(d.type)){
            const f=this.filters
            query+=(query.includes('?')?'&':'?')+new URLSearchParams({d1:f.from,d2:f.to,...(d.type==='moves'?{kw:f.q}:{})})
          }
          const rows=await this.api(query)
          if(seq===this.tick)this.rows=d.type==='production'?consolidate(rows):
            review?rows.filter(r=>!r.period_closed && r.audit==='待审核'):rows
        }else if(view==='statement'){
          const statement=await this.api('finance/statement?'+new URLSearchParams({kind:d.party,partner:row.partner,d1:route.from||'',d2:route.to||''}))
          if(seq===this.tick)this.detail=statement
        }else if(view==='form'){
          let doc
          if(route.edit){
            doc=await this.api(`mobile/document/${key}/${encodeURIComponent(route.edit)}`)
            if(seq!==this.tick)return
            this.checkProductionDetail(doc,route.edit,d.label)
            const h=doc.head
            if(!/^[0-9a-f]{64}$/.test(h.expected) || h.period_closed || h.mobile_posted || h.audit!=='待审核' ||
              h.unposted!==true || !Number.isInteger(h.revision) || !Array.isArray(h.actions) || !h.actions.includes('edit'))
              throw new Error('该单据已不可修改，请返回详情核对')
            if(keepDraft && (h.expected!==this.f.expected || h.revision!==this.f.revision))
              throw new Error('原单已变更，请返回详情重新核对')
          }
          const opts=d.type==='master'?{}:await this.api('mobile/options/'+key)
          if(seq!==this.tick)return
          if(keepDraft){
            this.checkDraftOptions(opts,doc?.head)
            this.opts=opts
            if(route.saveFailure){
              this.flash(route.saveFailure)
              delete route.saveFailure
            }
            return
          }
          this.f=d.type==='master'?{name:'',memo:'',price_in:0,price_sale:0}:{
            mdate:user.today,partner:'',wid:opts.warehouses?.length===1?opts.warehouses[0].id:'',wid_to:'',
            plan_num:'',dept:'',keyman:key==='transfer' && opts.transfer_keyman!==true?'':user.realname||user.username,
            receiver:'',memo:'',items:[],freight:0,misc_fee:0,discount:0,
            way:'转账',amount:'',account:'',account_to:'',category:'',invoicenum:'',billnum:'',...seed
          }
          if (d.funds && this.f.amount !== '') this.f.amount=jxcAmount.fmt(jxcAmount.check(this.f.amount))
          if(user.production?.[key]?.scope==='department' && opts.departments?.length===1)
            this.f.dept=key==='prod_out'?opts.departments[0].id:opts.departments[0].name
          if(doc){
            const h=doc.head
            const dept=opts.departments?.find(x=>x.name===h.dept)
            if(h.dept && !dept)throw new Error('原部门已不可用，请返回详情核对')
            Object.assign(this.f,{mdate:h.mdate,wid:h.wid,keyman:h.keyman||'',memo:h.memo||'',receiver:h.receiver||'',
              plan_num:h.plan_num,dept:(key==='prod_out'?dept?.id:dept?.name)??'',revision:h.revision,expected:h.expected,
              items:doc.items.map(x=>({...x,discont:100}))})
          }
          if(recheckForm){
            this.checkDraftOptions(opts,doc?.head)
            route.recordOwner=user.username
          }
          this.opts=opts
        }else if(view==='detail'){
          const id=encodeURIComponent(row.num)
          let data={head:row,items:[],logs:[]}
          if(d.lines){
            const path=d.type==='return'?'purchase':['bill','order'].includes(d.type)?d.path:'mobile/document/'+key
            data=await this.api(`${path}/${id}`)
            if(seq!==this.tick)return
            if(d.type==='order' && (typeof row.num!=='string' || !row.num.trim() || data?.head?.num!==row.num ||
              !Array.isArray(data.items) || !data.items.length || data.items.some(line=>line?.num!==row.num)))
              throw new Error('原单明细不匹配，请重新查询')
            if(d.type==='production')this.checkProductionDetail(data,row.num,d.label)
            if(this.stockReview || this.directMisc)checkMiscDetail(data,stockLabels[key] || d.label,row.num,row)
            if(key==='transfer'){
              for(const side of ['from','to']){
                const field='wid_'+side, name='wname_'+side, wid=data.head[field]
                data.head[name]=user.warehouses?.[wid] || data.head[name] || (row[field]===wid && row[name]) || (wid && `仓库 ${wid}`)
              }
            }
            if(d.type==='bill'){
              if(data.head?.num!==row.num)throw new Error('原单不匹配，请重新查询')
              if(!('review' in data)){
                const [steps,logs]=await Promise.all([this.api('approvals/'+id),this.api('approval/logs/'+id)])
                data.logs=logs;data.steps=steps
              }
              data.step=tradeApproval(data,key,row.num,user.tasks)
            }
          }else if(d.funds){
            data.head=(await this.api(d.query)).find(r=>r.num===row.num)
            if(!data.head)throw new Error('该单据已不存在')
          }
          if(seq===this.tick)this.detail=data
        }
      }catch(e){
        if(seq===this.tick)this.error=route.checkReview || (keepDraft && this.uncertain)?
          `提交结果未知，请返回列表核对原单及库存流水。${e.message}`:e.message
      }
      finally{
        if(seq===this.tick){
          this.loading=false
          if(route.scroll && !this.error)this.$nextTick(()=>{if(seq===this.tick)window.scrollTo(0,route.scroll)})
        }
      }
    },
    productionQuery(){
      const params=new URLSearchParams()
      if(this.route.pending)params.set('pending','1')
      if(this.route.mine)params.set('mine','1')
      if(!this.productionTask && this.filters.status==='待审核')params.set('awaiting','1')
      if(this.exactNum)params.set('num',this.exactNum)
      if(!this.acrossDates){
        params.set('d1',this.filters.from)
        params.set('d2',this.filters.to)
      }
      return this.d.query+'&'+params
    },
    async searchList(value){
      this.limit=40
      const previous=this.exactNum
      this.filters.q=value.trim()
      if(previous===this.exactNum)return
      const seq=++this.tick
      this.route.filters={...this.filters}
      this.rows=[]
      try {
        const rows=await this.api(this.productionQuery())
        if(seq===this.tick)this.rows=consolidate(rows)
      } catch(e){if(seq===this.tick)this.error=e.message}
    },
    applyFilters(){
      if(!this.acrossDates && this.filters.to && this.filters.from>this.filters.to)return this.flash('开始日期不能晚于结束日期')
      this.route.filters={...this.filters};this.route.scroll=0;this.route.limit=40;this.load()
    },
    choose(pick){
      if(pick==='products' && !this.f.wid)return this.flash('请先选择仓库')
      this.note=''
      this.modal={pick,q:'',title:pick==='products'?'选择商品':'选择'+this.d.partnerLabel}
      if(pick==='products')this.findProducts()
      this.$nextTick(()=>this.$refs.search?.focus())
    },
    close(){
      if(this.modal?.pick)this.note=''
      this.searchId++;clearTimeout(this.debounce);this.modal=null;this.searching=false;this.products=[]
    },
    findProducts(){
      if(this.modal?.pick!=='products')return
      this.note=''
      const n=++this.searchId
      clearTimeout(this.debounce);this.searching=true;this.products=[]
      this.debounce=setTimeout(async()=>{
        try {
          const list=await this.api('mobile/options/'+this.d.key+'/products?'+new URLSearchParams({wid:this.f.wid,kw:this.modal.q.trim()}))
          if(this.searchId===n)this.products=list
        }catch(e){if(this.searchId===n)this.flash(e.message)}finally{if(this.searchId===n)this.searching=false}
      },180)
    },
    select(p){
      const f=this.f
      if(this.modal.pick==='partners'){
        if(this.d.type==='order' && f.partner && f.partner!==p.name && (f.items.length || f.memo)){
          if(!confirm(`更换${this.d.partnerLabel}会清空当前明细和备注，确认更换？`))return this.close()
          f.items=[]
          f.memo=''
          delete this.currentLines.items
        }
        f.partner=p.name
      }else{
        if(f.items.some(r=>r.pid===p.id) && this.d.type!=='bill')return this.flash('已添加此商品，请直接修改数量')
        let price
        try { price=jxcAmount.fmt(jxcAmount.check(p.price)) } catch(e) {return this.flash(e.message)}
        f.items.push({pid:p.id,pname:p.name,pcode:p.code,spec:p.spec,unit:p.unit,available:p.available,count_version:p.count_version,
          qty:this.d.key==='check'?'':1,price,discont:100,batchno:'',memo:''})
      }
      this.close()
      this.$nextTick(()=>this.$refs.add?.scrollIntoView({block:'nearest'}))
    },
    save(){
      if(this.loading || this.error || this.busy || this.modal || this.uncertain || (this.route.edit && !this.inventoryVersion))return
      this.note=''
      try{
        const d=this.d, f=this.f, body=buildBody(d,f,this.opts)
        if(this.route.edit){
          body.revision=f.revision
          for(const item of body.items)if(item.memo===f.items[0].memo || !item.memo)item.memo=f.memo
        }
        else if(d.key==='prod_out' || d.receipt)body.request_id=requestId()
        const dept=this.opts.departments?.find(x=>x.id===f.dept)?.name || f.dept
        const summary=[f.partner || f.name || dept, f.plan_num, f.receiver, f.account, f.account_to && '转入 '+f.account_to,
          f.invoicenum, f.billnum,
          this.opts.warehouses?.find(w=>w.id===f.wid)?.name, f.wid_to && '调入 '+this.opts.warehouses?.find(w=>w.id===f.wid_to)?.name,
          d.key==='transfer' && body.keyman && '经手人：'+body.keyman,
          f.items?.length && `${f.items.length} 项`,d.priced?money(this.total):d.funds?money(f.amount):''].filter(Boolean)
        let text=messages[d.key] || messages[d.type]
        if(['misc_in','misc_out'].includes(d.key))text='保存为待审核，审核时变更库存。'
        this.modal={title:'保存'+d.label,summary:[this.route.edit,...summary].filter(Boolean).join(' · '),text,action:'save',body,
          num:this.route.edit,expected:this.inventoryVersion}
      }catch(e){this.flash(e.message)}
    },
    action([action,label]){
      if(this.busy || this.modal || this.uncertain || !this.actions.some(([key])=>key===action))return
      const r=this.head, d=this.d
      if(action==='edit')return this.go({view:'form',key:d.key,edit:r.num})
      if(action==='balance'){
        if(this.can(this.summaryKey,'statement') && partner(r))return this.go({view:'statement',key:this.summaryKey,row:{partner:partner(r)}})
        return this.go({view:'list',key:this.summaryKey,filters:{q:partner(r)}})
      }
      const text={
        convert:`按 ${this.user.today} 整单转换，金额 ${money(r.total)}，立即${this.target==='sale'?'扣减库存并记应收':'增加库存并记应付'}。`,
        recall:'当前审批步骤将失效，单据恢复待审核，库存和往来不变。',
        approve:'确认已核对单据并同意本级审批。',
        reverse:d.key==='prod_out'?'反审核将退回本单领用的原料，单据恢复待审核。':'反审核将撤销本单的库存变动，单据恢复待审核。',
        delete:this.user.delete_impact?.[d.key]+' 删除后不可恢复。',
        audit:d.key==='prod_in'?'审核只增加成品库存，原料由生产领料单扣减。':
          d.key==='prod_out'?'审核后将从领料仓库扣减本单材料。':
          this.postedInventory?'保存时已更新库存，审核只变更状态。':
          this.reviewedMisc?'审核后立即更新库存。':d.type==='bill'?'按现有审批流程处理，不重复记账。':'确认已核对单据。'
      }[action]
      const body=action==='approve'?this.detail.step:d.type==='bill' && ['audit','recall'].includes(action)?{...this.billReview}:null
      const expected=action==='delete' && d.type==='bill'?this.billDelete:this.inventoryVersion
      this.modal={title:action==='delete'?'删除'+d.label+'单据？':label,summary:[r.num,partner(r)||r.dept,r.receiver].filter(Boolean).join(' · '),text,action,body,expected,num:r.num}
    },
    async convertOrder(d,head,target){
      const quote=d.key==='quote',kind=quote?'quote':target
      const body={num:head.num,mdate:this.user.today,request_id:requestId()}
      const valid=r=>conversionMatches(r,kind,body,head.total,body.request_id)
      try{
        const result=await this.api(d.path+(quote?'/tosale':'/tobill'),'POST',body)
        if(valid(result))return result
        this.uncertain=true
      }catch(e){
        if(!this.uncertain)throw e
      }
      if(this.can(d.key) && this.can(d.key,'write') && this.can(target) && this.can(target,'write')){
        const r=await this.api(`order-receipt/${kind}?request_id=${body.request_id}`).catch(()=>null)
        if(valid(r) && r.replayed===true){
          this.uncertain=false
          return r
        }
      }
      throw new Error('转单结果未确认，请先核对来源单及出入库记录。')
    },
    async createBill(d,body){
      const invoice=d.type==='invoice', incoming=d.key==='prod_in', transfer=d.key==='transfer'
      const valid=r=>{
        if(incoming)return productionInMatches(r,body,body.request_id,this.can(d.key))
        if(d.key==='check')return countMatches(r,body,body.request_id)
        if(transfer)return transferMatches(r,body,body.request_id)
        if(d.type==='bill')return tradeMatches(r,d.key,body)
        if(d.type==='order')return orderMatches(r,d.key,body,body.request_id)
        if(d.type==='misc')return miscMatches(r,d.key,body,body.request_id)
        return typeof r?.num==='string' && r.num.trim() &&
          (!invoice || (d.key==='c_inv'?/^KP\d{11,}$/:/^GP\d{11,}$/).test(r.num))
      }
      try{
        const result=await this.api(d.path,'POST',body)
        if(valid(result))return result
        this.uncertain=true
        throw new Error('保存结果待核对，请先查询原单。')
      }catch(e){
        if(!this.uncertain || !this.can(d.key) || !this.can(d.key,'write'))throw e
        const path=incoming?'production/in-receipt?':transfer || d.key==='check'?`${d.key}/receipt?`:
          d.type==='misc' || d.type==='order'?`${d.path}/receipt?`:
          invoice?`invoices/receipt?itype=${encodeURIComponent(d.kind)}&`:
          d.funds?`bank/receipt?btype=${encodeURIComponent(d.kind)}&`:`trade-receipt/${d.key}?`
        const receipt=await this.api(path+'request_id='+body.request_id).catch(()=>null)
        if(receipt?.request_id!==body.request_id || !valid(receipt) || receipt.replayed!==true)throw e
        if(invoice){
          if(['itype','partner','amount','mdate','billnum','invoicenum'].some(k=>receipt[k]!==body[k]))throw e
        }else if(d.funds && (receipt.btype!==d.kind || receipt.amount!==body.amount))throw e
        if(d.type==='return' && (receipt.kind!==d.key ||
           !(d.key==='sale_return'?/^XT\d{11,}$/:/^CT\d{11,}$/).test(receipt.num) ||
           receipt.total!==jxcAmount.moneySumArray(body.items.map(lineTotal))))throw e
        this.uncertain=false
        return receipt
      }
    },
    async submit(){
      if(this.loading || this.error || this.busy || !this.modal || this.uncertain)return
      const m=this.modal, d=this.d, a=m.action, id=encodeURIComponent(this.head.num)
      const reviewing=this.recheckReview && ['audit','recall','reverse','approve','delete'].includes(a)
      if(reviewing)this.reviewNotice=''
      this.busy=true
      try{
        let result, dest=d.key, message='操作成功'
        if(reviewing && d.type==='bill' && m.num!==this.head.num)throw new Error('请刷新原单后重新核对')
        if((d.type==='production' || this.stockReview) && (a!=='save' || this.route.edit) && (!m.expected ||
          m.expected!==this.inventoryVersion || m.num!==(this.route.edit || this.head.num)))throw new Error('请刷新原单后重新核对')
        if(a==='save'){
          if(this.route.edit){
            result=await this.api(`mobile/document/${d.key}/${encodeURIComponent(this.route.edit)}`,'PUT',m.body,m.expected)
            if(result?.ok!==1 || result.num!==m.num){
              this.uncertain=true
              throw new Error('修改结果未确认，请重新查单')
            }
            this.flash('已修改 '+this.route.edit)
            this.route=this.trail.pop() || {view:'list',key:d.key}
            this.load()
            return
          }
          result=d.receipt?await this.createBill(d,m.body):await this.api(d.path,'POST',m.body)
          if(d.key==='prod_out' && (typeof result?.num!=='string' || !/^SCQ\d+$/.test(result.num) ||
            ('materials' in result && result.materials!==m.body.items.length) ||
            ('request_id' in result && result.request_id!==m.body.request_id) ||
            ('audit' in result && result.audit!=='待审核' && !(result.replayed===true && result.audit==='已审核')))){
            this.uncertain=true
            throw new Error('领料结果未确认，请先核对原单。')
          }
          message=result.replayed?(d.receipt?'已核实原单':'沿用已保存的领料单'):'已保存'
        }else if(a==='delete'){
          if(d.type==='bill' && (!m.expected || m.expected!==this.billDelete))throw new Error('请刷新原单后重新核对')
          result=await this.api(`mobile/document/${d.key}/${id}`,'DELETE',null,m.expected)
          if(result?.ok!==1 || (this.postedInventory || 'num' in result) && result.num!==m.num){
            this.uncertain=true
            throw new Error('删除结果未确认，请刷新单据')
          }
          this.flash('已删除 '+this.head.num)
          this.route=this.trail.pop() || {view:'list',key:d.key}
          this.load()
          return
        }else if(a==='convert'){
          dest=this.target
          result=await this.convertOrder(d,this.head,dest)
          message=result.replayed?'已核实原单':'已生成'+docs[dest].label
        }else if(a==='approve'){
          if(!m.body || m.body!==this.detail.step)throw new Error('审批步骤已变更，请刷新原单后重新核对')
          const remaining=this.detail.steps.filter(step=>step.status!=='已审批').length-1
          result=await this.api('approve/'+id,'POST',m.body)
          if(result?.ok!==1 || result.remain!==remaining || result.audit!==(remaining ? null : '已审核')){
            this.uncertain=true
            throw new Error('审批结果未确认，请核对原单')
          }
          message=result.remain?'已通过，等待下一步审批':'已审核'
        }else if(['audit','recall','reverse'].includes(a)){
          const base=d.type==='bill'?d.path:'mobile/document/'+d.key
          if(d.type==='bill' && (m.body?.action!==a || this.billReview?.expected!==m.body.expected))
            throw new Error('请刷新原单后重新核对')
          result=await this.api(`${base}/${id}/audit`,'POST',d.type==='bill'?m.body:{status:a==='audit'?'已审核':'待审核'},m.expected)
          if(d.type==='production' && result?.unchanged || this.stockReview && result?.unchanged===true)
            throw new Error('单据状态已变化，未重复操作')
          if(reviewing && (result?.ok!==1 || this.stockReview && !stockAuditMatches(result,m.num,m.expected,'已审核',this.postedInventory) ||
              d.type==='bill' && !(a==='audit'?['审批中','已审核']:['待审核']).includes(result.status))){
            this.uncertain=true
            throw new Error('操作结果未确认，请核对原单')
          }
          message=result.status || (a==='audit'?'已审核':'已恢复待审核')
        }else throw new Error('无效操作')
        const num=this.stockReview || this.directMisc || ['invoice','production','bill'].includes(d.type)?result.num:result.billnum || result.num
        if(!reviewing)this.flash(message+(num?' · '+num:''))
        if(a==='save' || a==='convert'){
          const row=dest==='transfer'?{num,keyman:m.body.keyman,wid_from:m.body.wid_from,wid_to:m.body.wid_to}:{num}
          if(this.can(dest) && num)this.show(dest,row,true)
          else if(this.can(dest))this.go({view:'list',key:dest},true)
          else this.previous()
        }else this.load()
      }catch(e){
        if(a==='save' && d.key==='prod_out' && e.duplicate && !this.route.refreshAfterSave){
          this.modal={...m,title:'可能重复领料',text:e.message,body:{...m.body,duplicate_confirmation:e.duplicate}}
          return
        }
        this.close()
        if(a==='convert' && this.uncertain)this.route.checkConversion=true
        if(this.route.edit && e.stale){
          this.f.expected=''
          this.reviewNotice=e.message
        }
        if(reviewing && this.token){
          if(this.uncertain){
            // Reading the current state cannot prove who committed the last change.
            this.route.checkReview=true
            if(d.type==='production' || this.stockReview || this.loading)this.load()
          }else this.load(e.message)
          return
        }
        if(this.route.refreshAfterSave && !this.uncertain)this.route.saveFailure=e.duplicate?'可能重复领料，请重新核对后保存。':e.message
        else if(!this.uncertain || (a!=='convert' && !this.lockedDraft))this.flash(e.message)
        if(a!=='save' && this.token && !this.uncertain)this.load()
      }finally{
        this.busy=false
        if(this.route.refreshAfterSave){
          delete this.route.refreshAfterSave
          this.load()
        }
      }
    }
  },
  mounted(){
    if(this.token)this.load()
    window.addEventListener('popstate',()=>{
      if(this.trail.length || this.modal || this.busy){
        this.back()
        if(this.trail.length || this.modal || this.view==='form')history.pushState({mobile:true},'')
      }
    })
    document.addEventListener('visibilitychange',()=>{
      if(document.hidden || !this.token)return
      if(this.busy){
        if(this.recheckDraft){
          this.route.refreshAfterSave=true
          this.close()
          this.loading=true
        }else if(this.view==='detail' && (this.d.type==='bill' || this.stockReview)){
          // Wait for the one in-flight write. Its completion reloads or leaves this page.
          this.close()
          this.loading=true
        }
        return
      }
      if(this.recheckDraft || this.recheckRecords && this.view==='list')return this.refresh()
      if(this.view==='detail' && this.recheckRecords)this.close()
      if(['tasks','home','detail'].includes(this.view) && !this.modal)this.load()
    })
  }
})
app.component('ico',{props:['name'],render(){return h(ElementPlusIconsVue[this.name] || ElementPlusIconsVue.Document,{class:'ico','aria-hidden':'true'})}})
app.mount('#app')
