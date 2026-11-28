import { useState } from 'react'
import { BarChart3, CircleAlert, Database, Package, ShoppingBag, Store, Wallet } from 'lucide-react'
import { loadMISDataset, summarizeMIS } from '../services/misAnalytics'
import { getMISDemoScenario, MIS_DEMO_SCENARIOS } from '../services/misDemoScenarios'

const money = (value, currencyCode) => {
  if (value == null || !currencyCode) return '—'
  const [whole, fraction] = String(value).split('.')
  const grouped = BigInt(whole).toLocaleString('vi-VN')
  return `${grouped}${fraction ? `,${fraction}` : ''} ${currencyCode}`
}

function MetricCard({ icon: Icon, title, value, note }) {
  return (
    <article className="misMetricCard">
      <div className="misMetricIcon"><Icon size={19} /></div>
      <div className="misMetricText">
        <span>{title}</span>
        <strong>{value}</strong>
        <small>{note}</small>
      </div>
    </article>
  )
}

export default function MISDemoDashboard() {
  const [scenarioId, setScenarioId] = useState(MIS_DEMO_SCENARIOS[0].id)
  const selectedScenario = getMISDemoScenario(scenarioId)
  
  // Use selected scenario's isolated simulated dataset, falling back to loadMISDataset('SIMULATED')
  const dataset = selectedScenario.dataset || loadMISDataset('SIMULATED')
  const summary = summarizeMIS(dataset)

  return (
    <main className="page misDemoPage">
      <div className="misDemoHeader">
        <div>
          <span className="eyebrow">MIS ANALYTICS FOUNDATION</span>
          <h1>Marketplace overview</h1>
          <p>Khung phân tích nội bộ, tách biệt khỏi luồng đặt hàng và thanh toán.</p>
        </div>
        <span className="misDemoBadge" role="status">
          <Database size={15} /> {summary.sourceStatus === 'DEMO_SIMULATED' ? 'SIMULATED DEMO' : summary.sourceMode}
        </span>
      </div>

      <section className="misSourceNotice" aria-label="Nguồn dữ liệu">
        <div className="misNoticeIcon"><CircleAlert size={19} /></div>
        <div>
          <strong>SIMULATED DEMO DATA — NOT REAL TRANSACTIONS</strong>
          <p>{summary.provenance} Dữ liệu mô phỏng độc lập trên frontend phục vụ trình diễn giao diện MIS, không gọi API hay kết nối database.</p>
        </div>
        <span className="misSourceStatus">{summary.sourceStatus}</span>
      </section>

      <section className="misMetricGrid" aria-label="Các chỉ số MIS">
        <MetricCard icon={ShoppingBag} title="Đơn hàng" value={summary.orderCount != null ? `${summary.orderCount} đơn` : '—'} note={summary.orderCount ? "Tổng đơn mô phỏng trong kịch bản" : "Chưa có bản ghi nguồn"} />
        <MetricCard icon={Wallet} title="Giá trị đơn hoàn tất" value={money(summary.completedPaidOrderValue, summary.currencyCode)} note={summary.completedPaidOrderValue ? "Đơn DELIVERED & PAID" : "Chờ xác nhận currency"} />
        <MetricCard icon={BarChart3} title="Giá trị đơn trung bình" value={money(summary.averageCompletedPaidOrderValue, summary.currencyCode)} note={summary.averageCompletedPaidOrderValue ? "AOV trên đơn hoàn tất" : "Chờ phê duyệt AOV"} />
        <MetricCard icon={Package} title="Sản phẩm hoạt động" value={summary.productCount != null ? `${summary.productCount} SP` : '—'} note={summary.productCount ? "Sản phẩm trạng thái ACTIVE" : "Chưa có catalog"} />
        <MetricCard icon={Store} title="Cửa hàng hoạt động" value={summary.shopCount != null ? `${summary.shopCount} shop` : '—'} note={summary.shopCount ? "Cửa hàng trạng thái ACTIVE" : "Chưa có nguồn"} />
      </section>

      <section className="dataCard misScenarioPanel" aria-labelledby="misScenarioHeading">
        <div className="misScenarioHeader">
          <div>
            <span className="eyebrow">SYNTHETIC SCENARIO EXPLORER</span>
            <h2 id="misScenarioHeading">Tình huống mô phỏng</h2>
            <p>Chọn kịch bản để quan sát cách các chỉ số KPI và biểu đồ tự động cập nhật nhất quán.</p>
          </div>
          <label className="misScenarioSelectLabel" htmlFor="misScenarioSelect">
            Chọn tình huống
            <select
              id="misScenarioSelect"
              value={scenarioId}
              onChange={event => setScenarioId(event.target.value)}
            >
              {MIS_DEMO_SCENARIOS.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
          </label>
        </div>
        <div className="misSyntheticNotice" role="note">
          <CircleAlert size={18} />
          <span>SIMULATED DEMO DATA — NOT REAL TRANSACTIONS. Khi chuyển kịch bản, các chỉ số KPI, cơ cấu đơn hàng và danh sách top sản phẩm sẽ được tự động tính toán lại từ bộ dữ liệu mô phỏng tương ứng.</span>
        </div>
        <h3>{selectedScenario.title}</h3>
        <p className="misScenarioSummary"><strong>SYNTHETIC SCENARIO — NOT PRODUCTION DATA</strong></p>
        <p className="misScenarioSummary">{selectedScenario.summary}</p>
        <dl className="misScenarioFacts">
          {selectedScenario.facts.map(fact => (
            <div key={fact.label}>
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
        <p className="misScenarioOutcome">{selectedScenario.outcome}</p>
      </section>

      <div className="misDemoGrid">
        <section className="dataCard misDataCard">
          <span className="eyebrow">ORDERS BREAKDOWN</span>
          <h2>Trạng thái đơn hàng</h2>
          {summary.statusCounts
            ? <ul className="misStatusList">{Object.entries(summary.statusCounts).map(([status, count]) => <li key={status}><span>{status}</span><b>{count} đơn</b></li>)}</ul>
            : <div className="misEmptyState"><ShoppingBag size={24} /><p>Chưa có dữ liệu đơn hàng demo để tổng hợp.</p></div>}
        </section>
        <section className="dataCard misDataCard">
          <span className="eyebrow">TOP PRODUCTS</span>
          <h2>Sản phẩm theo đơn hoàn tất</h2>
          {summary.topProducts === null
            ? <div className="misEmptyState"><Package size={24} /><p><strong>{selectedScenario.topProductsStatus || 'UNAVAILABLE'}</strong> — {selectedScenario.topProductsStatus === 'INCOMPLETE' ? 'dữ liệu item synthetic chưa đủ trường.' : selectedScenario.topProductsStatus === 'NOT DETERMINED' ? 'chưa xác định được nguồn và nhóm đơn đủ điều kiện.' : 'chưa có nguồn item MIS đầy đủ được xác nhận.'}</p></div>
            : summary.topProducts.length === 0
              ? <div className="misEmptyState"><Package size={24} /><p><strong>EMPTY</strong> — không có sản phẩm nào trong nhóm hoàn tất.</p></div>
              : <ul className="misStatusList">{summary.topProducts.slice(0, 5).map(product => <li key={product.product_id ?? product.product_name}><span>{product.product_name} · {product.quantity} sản phẩm</span><b>{money(product.gross_line_value_before_order_adjustments, summary.currencyCode)}</b></li>)}</ul>}
          <small className="misFootnote">Số liệu mô phỏng minh họa cách tổng hợp sản phẩm theo đơn DELIVERED & PAID.</small>
        </section>
      </div>

      <section className="dataCard misDefinitions">
        <span className="eyebrow">ĐỊNH NGHĨA VÀ GIỚI HẠN</span>
        <h2>Nguyên tắc tổng hợp số liệu kế toán thận trọng</h2>
        <ul>
          <li><strong>Giá trị đơn hoàn tất:</strong> Chỉ cộng `total_amount` của đơn đạt đồng thời hai trạng thái `DELIVERED` và `PAID`.</li>
          <li><strong>Giá trị đơn trung bình (AOV):</strong> Chia giá trị nhóm hoàn tất cho đúng số đơn trong nhóm đó, không chia cho toàn bộ đơn đặt hàng.</li>
          <li><strong>Đơn chưa thanh toán / COD chờ đối soát:</strong> Không được ghi nhận vào doanh số hoàn tất cho đến khi có xác nhận thanh toán.</li>
          <li><strong>Cảnh báo minh bạch:</strong> Toàn bộ dữ liệu hiển thị trên trang này là <em>SIMULATED DEMO DATA — NOT REAL TRANSACTIONS</em>, không phản ánh kết quả kinh doanh thực tế của AI FLOWER.</li>
        </ul>
      </section>

      <div className="misDemoFooter">SIMULATED DEMO DATA — NOT REAL TRANSACTIONS · Hoạt động độc lập trên Frontend · Không kết nối DB.</div>
    </main>
  )
}
