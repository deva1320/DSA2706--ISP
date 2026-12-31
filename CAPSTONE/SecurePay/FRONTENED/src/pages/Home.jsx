import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Database,
  FileCheck2,
  KeyRound,
  Lock,
  Menu,
  QrCode,
  ScanLine,
  Search,
  ShieldCheck,
  ShieldOff,
  X,
} from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { getDashboardPathForRole } from '../context/AuthContext';

const HOME_TABS = [
  { id: 'overview', label: 'Overview', targetId: 'hero' },
  { id: 'how-it-works', label: 'How It Works', targetId: 'how-it-works' },
  { id: 'security', label: 'Security', targetId: 'security' },
  { id: 'features', label: 'Features', targetId: 'features' },
];

const FEATURE_SHORTCUTS = [
  {
    id: 'signed-qr',
    label: 'Signed QR Generation',
    keywords: 'sign generate merchant ecdsa p256 nonce',
    targetId: 'how-it-works',
  },
  {
    id: 'qr-verify',
    label: 'QR Verification',
    keywords: 'scan upload camera verify signature merchant',
    targetId: 'security',
  },
  {
    id: 'replay-shield',
    label: 'Replay Attack Protection',
    keywords: 'replay duplicate nonce unique postgresql fraud alert',
    targetId: 'features',
  },
  {
    id: 'faq',
    label: 'Frequently Asked Questions',
    keywords: 'faq simulated payment bank upi google oauth',
    targetId: 'faq',
  },
];

const FAQ_ITEMS = [
  {
    q: 'Does SecurePay transfer real money or connect to UPI / bank accounts?',
    a: 'No. SecurePay is a cryptographic QR payment verification system demonstrating ECDSA P-256 signing, authoritative verification, and PostgreSQL replay protection. All verified transactions represent simulated payment verifications only.',
  },
  {
    q: 'How does SecurePay detect QR tampering or forged payment codes?',
    a: 'Every QR request is serialized as canonical JSON and signed server-side using ECDSA NIST P-256 (secp256r1) + SHA-256. Altering the amount, currency, merchant code, request ID, expiry, or nonce invalidates the signature immediately.',
  },
  {
    q: 'What prevents someone from scanning the same QR code twice?',
    a: 'Each signed QR embeds a single-use cryptographic nonce persisted with a PostgreSQL unique constraint in used_nonces. Once verified, any sequential or concurrent reuse triggers a replay rejection and logs a fraud alert.',
  },
];

export function Home() {
  const {
    user,
    isAuthenticated,
    authStatusIndicator,
    resetRedirectIndicator,
  } = useAuth();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [activeTab, setActiveTab] = useState('overview');
  const [searchQuery, setSearchQuery] = useState('');
  const [openFaqIdx, setOpenFaqIdx] = useState(0);

  useEffect(() => {
    if (authStatusIndicator === 'redirecting') {
      resetRedirectIndicator?.();
    }
  }, [authStatusIndicator, resetRedirectIndicator]);

  const ctaTarget = isAuthenticated ? getDashboardPathForRole(user?.role) : '/login';
  const navCtaLabel = isAuthenticated ? 'Go to Dashboard' : 'Sign In';

  const matchingFeatures = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    return FEATURE_SHORTCUTS.filter(
      (item) =>
        item.label.toLowerCase().includes(q) || item.keywords.includes(q)
    );
  }, [searchQuery]);

  function scrollToSection(sectionId, tabId) {
    if (tabId) setActiveTab(tabId);
    if (typeof document !== 'undefined') {
      const el = document.getElementById(sectionId);
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
  }

  function handleFeatureSearchSubmit(event) {
    event.preventDefault();
    if (matchingFeatures.length > 0) {
      scrollToSection(matchingFeatures[0].targetId);
      return;
    }
    scrollToSection('security', 'security');
  }

  return (
    <div className="min-h-screen bg-[#F7F7FA] text-[#172033] flex flex-col">
      {/* Top navigation */}
      <header className="sticky top-0 z-30 bg-white border-b border-[#E8E8EF]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2.5 shrink-0">
            <span className="w-9 h-9 rounded-xl bg-[#5F259F] text-white flex items-center justify-center shadow-xs">
              <QrCode className="w-5 h-5" />
            </span>
            <span className="font-bold text-lg tracking-tight text-[#172033]">
              SecurePay
            </span>
          </Link>

          <nav className="hidden sm:flex items-center gap-7 text-sm font-medium text-[#697386]">
            <a
              href="#hero"
              onClick={() => setActiveTab('overview')}
              className="hover:text-[#5F259F] transition-colors"
            >
              Home
            </a>
            <a
              href="#security"
              onClick={() => setActiveTab('security')}
              className="hover:text-[#5F259F] transition-colors"
            >
              Security
            </a>
          </nav>

          <div className="hidden sm:flex items-center gap-3">
            <Link
              to={ctaTarget}
              className="inline-flex items-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-semibold px-4 py-2 shadow-xs transition-colors"
            >
              <span>{navCtaLabel}</span>
              <ArrowRight className="w-4 h-4" />
            </Link>
          </div>

          <button
            type="button"
            onClick={() => setMobileMenuOpen((prev) => !prev)}
            className="sm:hidden p-2 rounded-lg text-[#697386] hover:bg-[#F3EAFE] hover:text-[#5F259F]"
            aria-label="Toggle navigation menu"
          >
            {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>
        </div>

        {mobileMenuOpen && (
          <div className="sm:hidden border-t border-[#E8E8EF] bg-white px-4 py-4 space-y-3">
            <a
              href="#hero"
              onClick={() => {
                setMobileMenuOpen(false);
                setActiveTab('overview');
              }}
              className="block text-sm font-medium text-[#172033] py-1.5"
            >
              Home
            </a>
            <a
              href="#security"
              onClick={() => {
                setMobileMenuOpen(false);
                setActiveTab('security');
              }}
              className="block text-sm font-medium text-[#172033] py-1.5"
            >
              Security
            </a>
            <Link
              to={ctaTarget}
              onClick={() => setMobileMenuOpen(false)}
              className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] text-white text-sm font-semibold px-4 py-2.5"
            >
              <span>{navCtaLabel}</span>
              <ArrowRight className="w-4 h-4" />
            </Link>
          </div>
        )}
      </header>

      <main className="flex-1">
        {/* Centered Category Navigation + Search */}
        <section className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 pt-8 pb-4 space-y-5">
          <div className="flex justify-center">
            <div
              role="tablist"
              aria-label="Explore SecurePay sections"
              className="inline-flex flex-wrap items-center justify-center gap-1 rounded-2xl bg-[#F3EAFE] p-1.5 border border-[#7B3FC6]/20"
            >
              {HOME_TABS.map((tab) => {
                const isActive = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    onClick={() => scrollToSection(tab.targetId, tab.id)}
                    className={`px-4 py-2 rounded-xl text-xs sm:text-sm font-semibold transition-all ${
                      isActive
                        ? 'bg-[#5F259F] text-white shadow-xs'
                        : 'text-[#5F259F] hover:bg-white/70'
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>
          </div>

          <form
            onSubmit={handleFeatureSearchSubmit}
            className="max-w-xl mx-auto relative"
          >
            <Search className="w-4 h-4 text-[#697386] absolute left-4 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="search"
              aria-label="Explore SecurePay security features"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Explore SecurePay security features"
              className="w-full pl-11 pr-24 py-3 rounded-2xl border border-[#E8E8EF] bg-white text-sm text-[#172033] placeholder:text-[#697386] shadow-card focus:outline-none focus:ring-2 focus:ring-[#5F259F]/20 focus:border-[#5F259F]"
            />
            <button
              type="submit"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] text-white text-xs font-semibold px-3.5 py-1.5 transition-colors"
            >
              Jump
            </button>

            {matchingFeatures.length > 0 && (
              <div className="mt-2 rounded-2xl border border-[#E8E8EF] bg-white shadow-elevated p-2 space-y-1">
                {matchingFeatures.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      scrollToSection(item.targetId);
                      setSearchQuery('');
                    }}
                    className="w-full flex items-center justify-between px-3 py-2 rounded-xl text-left text-xs sm:text-sm font-medium text-[#172033] hover:bg-[#F3EAFE] hover:text-[#5F259F] transition-colors"
                  >
                    <span>{item.label}</span>
                    <ArrowRight className="w-3.5 h-3.5 text-[#5F259F]" />
                  </button>
                ))}
              </div>
            )}
          </form>
        </section>

        {/* Main Horizontal Split Hero Card */}
        <section id="hero" className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-4 sm:py-6">
          <div className="bg-white border border-[#E8E8EF] rounded-3xl shadow-elevated overflow-hidden grid grid-cols-1 lg:grid-cols-12">
            {/* Left Purple Brand Illustration */}
            <div className="lg:col-span-5 bg-gradient-to-br from-[#4B168C] via-[#5F259F] to-[#7B3FC6] p-7 sm:p-9 text-white flex flex-col justify-between gap-6">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <span className="w-9 h-9 rounded-xl bg-white/15 border border-white/20 flex items-center justify-center">
                    <QrCode className="w-5 h-5 text-white" />
                  </span>
                  <div>
                    <p className="text-xs font-semibold">Cryptographic Shield</p>
                    <p className="text-[11px] text-[#F3EAFE]/80 font-mono">sp-ecdsa-p256-v1</p>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-[#159B72] text-white">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Verified
                </span>
              </div>

              <div className="rounded-2xl bg-white text-[#172033] p-5 shadow-lg space-y-4">
                <div className="flex items-center gap-4">
                  <div className="w-20 h-20 rounded-xl bg-[#F3EAFE] border border-[#7B3FC6]/25 flex items-center justify-center shrink-0">
                    <QrCode className="w-12 h-12 text-[#5F259F]" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#697386]">
                      Simulated Request
                    </p>
                    <p className="text-2xl font-bold text-[#172033]">INR 250.00</p>
                    <p className="text-xs font-mono text-[#5F259F] truncate">
                      alg: ECDSA-SHA256
                    </p>
                  </div>
                </div>
                <div className="flex items-center justify-between pt-3 border-t border-[#E8E8EF] text-xs">
                  <span className="font-mono text-[#697386]">Curve: secp256r1</span>
                  <span className="font-semibold text-[#159B72]">Nonce Consumed</span>
                </div>
              </div>

              <p className="text-xs text-[#F3EAFE]/90 leading-relaxed">
                Signed QR requests are verified authoritatively against PostgreSQL and never settle real bank or UPI funds.
              </p>
            </div>

            {/* Right Hero Copy + 3 Feature Buttons + CTAs */}
            <div className="lg:col-span-7 p-7 sm:p-10 flex flex-col justify-center space-y-6">
              <div className="inline-flex items-center gap-2 self-start rounded-full bg-[#F3EAFE] border border-[#7B3FC6]/25 px-3.5 py-1 text-xs font-semibold text-[#5F259F]">
                <ShieldCheck className="w-3.5 h-3.5" />
                <span>ECDSA P-256 · Google OIDC · Replay Protection</span>
              </div>

              <div>
                <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-[#172033] leading-[1.14]">
                  Secure QR Payments.{' '}
                  <span className="text-[#5F259F]">Verified with Confidence.</span>
                </h1>
                <p className="text-sm sm:text-base text-[#697386] mt-3 leading-relaxed">
                  Issue tamper-evident payment QR requests signed on the server, verify cryptographic integrity across every scan, and prevent duplicate replay consumption atomically in Neon PostgreSQL.
                </p>
              </div>

              {/* Three Interactive Feature Cards */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <button
                  type="button"
                  onClick={() => scrollToSection('how-it-works', 'how-it-works')}
                  className="text-left rounded-2xl border border-[#E8E8EF] bg-[#F7F7FA] hover:bg-[#F3EAFE] hover:border-[#7B3FC6]/40 p-3.5 transition-colors group"
                >
                  <QrCode className="w-4 h-4 text-[#5F259F] mb-2" />
                  <span className="block text-xs font-bold text-[#172033] group-hover:text-[#5F259F]">
                    1. Signed QR Generation
                  </span>
                  <span className="block text-[11px] text-[#697386] mt-0.5">
                    ECDSA P-256 requests
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => scrollToSection('security', 'security')}
                  className="text-left rounded-2xl border border-[#E8E8EF] bg-[#F7F7FA] hover:bg-[#F3EAFE] hover:border-[#7B3FC6]/40 p-3.5 transition-colors group"
                >
                  <ScanLine className="w-4 h-4 text-[#5F259F] mb-2" />
                  <span className="block text-xs font-bold text-[#172033] group-hover:text-[#5F259F]">
                    2. QR Verification
                  </span>
                  <span className="block text-[11px] text-[#697386] mt-0.5">
                    Server-enforced checks
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => scrollToSection('features', 'features')}
                  className="text-left rounded-2xl border border-[#E8E8EF] bg-[#F7F7FA] hover:bg-[#F3EAFE] hover:border-[#7B3FC6]/40 p-3.5 transition-colors group"
                >
                  <ShieldOff className="w-4 h-4 text-[#159B72] mb-2" />
                  <span className="block text-xs font-bold text-[#172033] group-hover:text-[#5F259F]">
                    3. Replay Attack Protection
                  </span>
                  <span className="block text-[11px] text-[#697386] mt-0.5">
                    Atomic single-use nonce
                  </span>
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-3.5 pt-1">
                <Link
                  to={ctaTarget}
                  className="inline-flex items-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white font-semibold text-sm sm:text-base px-6 py-3 shadow-card transition-colors"
                >
                  <span>{isAuthenticated ? 'Go to Dashboard' : 'Get Started'}</span>
                  <ArrowRight className="w-4 h-4" />
                </Link>
                <a
                  href="#security"
                  onClick={() => setActiveTab('security')}
                  className="inline-flex items-center gap-2 rounded-xl border border-[#E8E8EF] bg-white hover:bg-[#F3EAFE]/60 hover:border-[#7B3FC6]/30 text-[#172033] font-semibold text-sm sm:text-base px-6 py-3 transition-colors"
                >
                  <span>Explore Security</span>
                </a>
              </div>
            </div>
          </div>
        </section>

        {/* How SecurePay Works */}
        <section id="how-it-works" className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-12 sm:py-14">
          <div className="text-center max-w-2xl mx-auto mb-9">
            <span className="inline-flex px-3 py-1 rounded-full text-xs font-semibold bg-[#F3EAFE] text-[#5F259F]">
              End-to-End Verification Flow
            </span>
            <h2 className="text-2xl sm:text-3xl font-bold text-[#172033] mt-3">
              How SecurePay Works
            </h2>
            <p className="text-sm sm:text-base text-[#697386] mt-2">
              Three server-enforced steps guarantee every QR request is authentic, bounded in time, and verified once.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            <article className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 space-y-3">
              <div className="w-11 h-11 rounded-xl bg-[#F3EAFE] text-[#5F259F] flex items-center justify-center">
                <QrCode className="w-5 h-5" />
              </div>
              <h3 className="text-lg font-bold text-[#172033]">Generate a Signed QR</h3>
              <p className="text-sm text-[#697386] leading-relaxed">
                Merchants create requests bound to amount, INR currency, expiry window, key ID, and a cryptographic nonce signed server-side.
              </p>
            </article>

            <article className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 space-y-3">
              <div className="w-11 h-11 rounded-xl bg-[#F3EAFE] text-[#5F259F] flex items-center justify-center">
                <ScanLine className="w-5 h-5" />
              </div>
              <h3 className="text-lg font-bold text-[#172033]">Scan and Verify</h3>
              <p className="text-sm text-[#697386] leading-relaxed">
                Customers scan with camera or image upload. Flask verifies the ECDSA signature, merchant identity, stored amount, and expiry.
              </p>
            </article>

            <article className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 space-y-3">
              <div className="w-11 h-11 rounded-xl bg-[#159B72]/10 text-[#159B72] flex items-center justify-center">
                <ShieldOff className="w-5 h-5" />
              </div>
              <h3 className="text-lg font-bold text-[#172033]">Replay Attack Protection</h3>
              <p className="text-sm text-[#697386] leading-relaxed">
                Neon PostgreSQL enforces unique nonce consumption atomically, rejecting duplicate or concurrent reuse and alerting admins.
              </p>
            </article>
          </div>
        </section>

        {/* Security Architecture & Why SecurePay */}
        <section id="security" className="bg-white border-y border-[#E8E8EF]">
          <div id="features" className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-12 sm:py-16 grid grid-cols-1 lg:grid-cols-2 gap-8">
            <div className="rounded-2xl border border-[#E8E8EF] bg-[#F7F7FA] p-6 sm:p-8 space-y-4">
              <div className="w-11 h-11 rounded-xl bg-[#5F259F] text-white flex items-center justify-center">
                <KeyRound className="w-5 h-5" />
              </div>
              <h2 className="text-xl sm:text-2xl font-bold text-[#172033]">
                Security Architecture
              </h2>
              <p className="text-sm text-[#697386] leading-relaxed">
                Canonical JSON payloads are signed with NIST P-256 (secp256r1) private keys kept exclusively on the server. Public-key lookup selects trusted keys by <code className="font-mono text-[#5F259F]">kid</code>, rejecting tampered amounts, altered merchants, unknown keys, or expired requests.
              </p>
              <ul className="space-y-2 text-xs sm:text-sm text-[#172033] pt-1">
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 text-[#159B72] shrink-0" />
                  <span>Deterministic canonical JSON + SHA-256 signature verification</span>
                </li>
                <li className="flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 text-[#159B72] shrink-0" />
                  <span>Zero private key material ever sent to browser clients</span>
                </li>
              </ul>
            </div>

            <div className="rounded-2xl border border-[#E8E8EF] bg-[#F7F7FA] p-6 sm:p-8 space-y-4">
              <div className="w-11 h-11 rounded-xl bg-[#111827] text-white flex items-center justify-center">
                <Database className="w-5 h-5" />
              </div>
              <h2 className="text-xl sm:text-2xl font-bold text-[#172033]">
                Why SecurePay?
              </h2>
              <p className="text-sm text-[#697386] leading-relaxed">
                Built around Google OpenID Connect + PKCE authentication, CSRF/Origin checks, role-isolated dashboards, immutable PostgreSQL audit trails, and real-time fraud-alert triage.
              </p>
              <ul className="space-y-2 text-xs sm:text-sm text-[#172033] pt-1">
                <li className="flex items-center gap-2">
                  <FileCheck2 className="w-4 h-4 text-[#5F259F] shrink-0" />
                  <span>Dedicated Customer, Merchant, and Admin workspaces</span>
                </li>
                <li className="flex items-center gap-2">
                  <Lock className="w-4 h-4 text-[#5F259F] shrink-0" />
                  <span>Simulated payment verification only — no real bank or UPI transfers occur</span>
                </li>
              </ul>
            </div>
          </div>
        </section>

        {/* Frequently Asked Questions */}
        <section id="faq" className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-12 sm:py-14 space-y-6">
          <div className="text-center">
            <h2 className="text-2xl font-bold text-[#172033]">
              Frequently Asked Questions
            </h2>
            <p className="text-sm text-[#697386] mt-1">
              Key details about SecurePay cryptographic verification and simulated payments.
            </p>
          </div>
          <div className="space-y-3">
            {FAQ_ITEMS.map((item, idx) => {
              const isOpen = openFaqIdx === idx;
              return (
                <div
                  key={item.q}
                  className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card overflow-hidden"
                >
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setOpenFaqIdx(isOpen ? -1 : idx)}
                    className="w-full px-5 py-4 flex items-center justify-between gap-3 text-left text-sm font-semibold text-[#172033] hover:bg-[#F3EAFE]/40 transition-colors"
                  >
                    <span>{item.q}</span>
                    {isOpen ? (
                      <ChevronUp className="w-4 h-4 text-[#5F259F] shrink-0" />
                    ) : (
                      <ChevronDown className="w-4 h-4 text-[#697386] shrink-0" />
                    )}
                  </button>
                  {isOpen && (
                    <div className="px-5 pb-4 text-sm text-[#697386] leading-relaxed border-t border-[#E8E8EF] pt-3">
                      {item.a}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="bg-[#111827] text-slate-300 border-t border-[#1F2937]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-8 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 text-xs">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-white font-semibold text-sm">
              <QrCode className="w-4 h-4 text-[#7B3FC6]" />
              <span>SecurePay — Secure QR Code Payment Verification System</span>
            </div>
            <p className="text-slate-400">
              Simulated payment verification demonstration using ECDSA P-256, Google OIDC, and Neon PostgreSQL. No real money or bank/UPI transfers occur.
            </p>
          </div>
          <div className="flex items-center gap-5 shrink-0">
            <a href="#security" className="hover:text-white transition-colors">
              Security
            </a>
            <Link to={ctaTarget} className="text-[#C4B5FD] hover:text-white font-semibold">
              {navCtaLabel}
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
export default Home;
