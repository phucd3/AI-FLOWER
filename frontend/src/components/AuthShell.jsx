import { Link, NavLink, useLocation } from 'react-router-dom'
import { Sparkles } from 'lucide-react'

const PETAL_GLYPHS = ['🌸', '🌷', '🌺', '💮', '🌼']
/* Deterministic petal positions so the animation never changes between renders. */
const PETALS = Array.from({ length: 16 }, (_, index) => ({
  id: index,
  glyph: PETAL_GLYPHS[index % PETAL_GLYPHS.length],
  left: `${(index * 6.4 + 3) % 95}%`,
  delay: `${(-(index * 0.9)).toFixed(2)}s`,
  duration: `${11 + (index % 6) * 1.7}s`,
  size: `${13 + (index % 4) * 5}px`,
  drift: index % 2 ? '40px' : '-48px',
}))

export default function AuthShell({ badge, title, text, points = [], quote, tabs = [], children }) {
  const location = useLocation()
  const activeTab = tabs.findIndex(tab => tab.to === location.pathname)
  const tabsClass = `authTabs${activeTab === 1 ? ' isSecond' : ''}`
  return <main className="authPage">
    <section className="authVisual">
      <span className="authAura a1" aria-hidden="true" />
      <span className="authAura a2" aria-hidden="true" />
      <span className="authAura a3" aria-hidden="true" />
      <div className="authPetals" aria-hidden="true">
        {PETALS.map(petal => <span
          key={petal.id}
          className="authPetal"
          style={{ left: petal.left, animationDelay: petal.delay, animationDuration: petal.duration, fontSize: petal.size, '--drift': petal.drift }}
        >{petal.glyph}</span>)}
      </div>
      <div className="authVisualInner">
        <Link className="authBrand" to="/"><span>🌸</span><div><b>AI FLOWER</b><small>Marketplace</small></div></Link>
        <span className="authBadge"><Sparkles size={14} /> {badge}</span>
        <h1 className="authVisualTitle">{title}</h1>
        <p className="authVisualText">{text}</p>
        {points.length > 0 && <ul className="authPoints">
          {points.map((point, index) => <li className="authPoint" key={point.title} style={{ animationDelay: `${0.2 + index * 0.13}s` }}>
            <span className="authPointIcon">{point.icon}</span>
            <div><b>{point.title}</b><small>{point.text}</small></div>
          </li>)}
        </ul>}
        {quote && <blockquote className="authQuote"><p>“{quote.text}”</p><footer>{quote.author}</footer></blockquote>}
      </div>
    </section>
    <section className="authPanel">
      <div className="authCardWrap">
        {tabs.length > 1 && <nav className={tabsClass} aria-label="Chọn hình thức tài khoản">
          {tabs.map(tab => <NavLink key={tab.to} to={tab.to} className={({ isActive }) => `authTab${isActive ? ' isActive' : ''}`}>{tab.label}</NavLink>)}
        </nav>}
        {children}
      </div>
    </section>
  </main>
}
