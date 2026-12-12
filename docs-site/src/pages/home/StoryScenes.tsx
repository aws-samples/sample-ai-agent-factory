import type { JourneyStage } from '../../content/data';
import { picture, pictureUses } from '../../content/platformPicture';
import styles from './JourneyStory.module.css';

const LABEL_PROPS = { textAnchor: 'middle' } as const;
const GLOW_PROPS = { filter: 'url(#story-glow)' } as const;

/**
 * The gradients and filters every scene refers to, once, in a drawing of no size. They are not kept
 * inside a scene: a scene that is not displayed (the intro has one drawing per window width) would take
 * its definitions with it.
 */
function SceneDefs() {
  return (
    <svg className={styles.sceneDefs} width="0" height="0" focusable="false" aria-hidden="true">
      <defs>
        <linearGradient id="story-layer-gradient" x1="0" y1="0" x2="1" y2="1">
          <stop className={styles.layerStopLight} />
          <stop offset="1" className={styles.layerStopDark} />
        </linearGradient>
        <filter id="story-glow" x="-100%" y="-100%" width="300%" height="300%">
          <feGaussianBlur stdDeviation="7" result="blur" />
          <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
        <filter id="story-shadow" x="-30%" y="-30%" width="160%" height="180%">
          <feDropShadow dx="0" dy="12" stdDeviation="18" className={styles.shadowColor} floodOpacity=".45" />
        </filter>
      </defs>
    </svg>
  );
}

function SceneFrame({ children, className, viewBox = '0 0 1000 760', preserveAspectRatio, drawing }: {
  children: React.ReactNode; className?: string; viewBox?: string; preserveAspectRatio?: string;
  /** Names the drawing where a scene has one per window width. */
  drawing?: 'wide' | 'compact';
}) {
  return (
    <svg
      className={[styles.scene, className].filter(Boolean).join(' ')}
      data-drawing={drawing}
      viewBox={viewBox}
      preserveAspectRatio={preserveAspectRatio}
      fill="none"
      focusable="false"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

function Card({ x, y, width, height, title, subtitle, detail, tone = 'default' }: {
  x: number; y: number; width: number; height: number; title: string; subtitle: string; detail?: string;
  tone?: 'default' | 'green' | 'violet';
}) {
  const center = x + width / 2;
  return (
    <g className={styles[`card-${tone}`]} filter="url(#story-shadow)">
      <rect className={styles.cardFill} x={x} y={y} width={width} height={height} rx="16" />
      <rect className={styles.cardStroke} x={x} y={y} width={width} height={height} rx="16" />
      <text x={center} y={y + height * .36} {...LABEL_PROPS} className={styles.cardKicker}>{subtitle}</text>
      <text x={center} y={y + height * .59} {...LABEL_PROPS} className={styles.cardTitle}>{title}</text>
      {detail && <text x={center} y={y + height * .79} {...LABEL_PROPS} className={styles.cardDetail}>{detail}</text>}
    </g>
  );
}

/** Left edge of the three use cards in the wide drawing, and in the drawing for a narrow window. */
const USE_X = [178, 436, 694];
const COMPACT_USE_X = [24, 141, 258];

/**
 * The picture the site opens with: three ways an enterprise uses agents, the platform they land on
 * (the part this repository implements), the data under it, and security around all of it. Every
 * label comes from `platformPicture.ts`, which the concept page's figure reads too. A heading above
 * the frame says what the picture shows; only the wide drawing has room for it.
 *
 * It is drawn twice. The labels of the wide drawing cannot be read once it is scaled to a phone, so a
 * narrow window gets a drawing of its own. That one fills its box, which the stylesheet places under
 * the chapter links and above the first line of the intro: its height is 258 of its 390 units.
 */
export function IntroScene() {
  const { heading, security, platform, data } = picture;
  return (
    <>
      <SceneFrame className={styles.sceneWide} drawing="wide">
        <g filter="url(#story-shadow)">
          <rect className={styles.glass} x="255" y="18" width="600" height="132" rx="20" />
          <text x="289" y="52" className={styles.sceneLabel}>{heading.label.toUpperCase()}</text>
          <circle className={styles.accentFill} cx="813" cy="48" r="5" {...GLOW_PROPS} />
          {heading.lines.map((line, index) => (
            <text key={line} x="289" y={94 + index * 33} className={styles.glassTitle}>{line}</text>
          ))}
        </g>
        <path className={styles.accentStroke} d="M555 150V192" strokeDasharray="3 5" />
        <rect className={styles.secureWrap} x="150" y="192" width="810" height="536" rx="26" />
        <rect className={styles.secureTab} x="180" y="183" width="166" height="18" />
        <text x="192" y="196" className={styles.secureLabel}>{security.label.toUpperCase()}</text>
        {pictureUses.map((use, index) => {
          const x = USE_X[index];
          const center = x + 119;
          return (
            <g key={use.id}>
              <rect className={styles.useCard} x={x} y="232" width="238" height="140" rx="16" filter="url(#story-shadow)" />
              <text x={center} y="297" {...LABEL_PROPS} className={styles.useTitle}>{use.title}</text>
              <text x={center} y="325" {...LABEL_PROPS} className={styles.cardDetail}>{use.agents.toUpperCase()}</text>
              <path className={styles.accountLinks} d={`M${center} 372V424`} strokeWidth="1.5" />
              <circle className={styles.accentFill} cx={center} cy="398" r="5" {...GLOW_PROPS} />
            </g>
          );
        })}
        <rect className={styles.platformBar} x="178" y="424" width="754" height="150" rx="20" filter="url(#story-shadow)" />
        <text x="212" y="460" className={styles.platformKicker}>{platform.kicker.toUpperCase()}</text>
        <text x="212" y="500" className={styles.platformTitle}>{platform.title}</text>
        <text x="212" y="530" className={styles.code}>{platform.parts}</text>
        <text x="212" y="554" className={styles.cardDetail}>{platform.promise.toUpperCase()}</text>
        <rect className={styles.hereBadge} x="740" y="446" width="166" height="30" rx="15" />
        <text x="823" y="466" {...LABEL_PROPS} className={styles.hereText}>{platform.here.toUpperCase()}</text>
        <rect className={styles.dataBar} x="178" y="604" width="754" height="88" rx="16" />
        <text x="212" y="640" className={styles.dataLabel}>{data.label.toUpperCase()}</text>
        <text x="212" y="666" className={styles.code}>{data.line}</text>
      </SceneFrame>

      <SceneFrame className={styles.sceneCompact} drawing="compact" viewBox="0 50 390 258" preserveAspectRatio="xMidYMin meet">
        <rect className={styles.secureWrap} x="12" y="62" width="366" height="238" rx="16" />
        <rect className={styles.secureTab} x="26" y="55" width="118" height="14" />
        <text x="33" y="65" className={`${styles.secureLabel} ${styles.compactTag}`}>{security.label.toUpperCase()}</text>
        {pictureUses.map((use, index) => {
          const x = COMPACT_USE_X[index];
          const center = x + 54;
          return (
            <g key={use.id}>
              <rect className={styles.useCard} x={x} y="82" width="108" height="62" rx="10" filter="url(#story-shadow)" />
              {use.title.split(' ').map((word, line) => (
                <text key={word} x={center} y={110 + line * 15} {...LABEL_PROPS} className={styles.compactTitle}>{word}</text>
              ))}
              <path className={styles.accountLinks} d={`M${center} 144V162`} strokeWidth="1.25" />
              <circle className={styles.accentFill} cx={center} cy="153" r="3" />
            </g>
          );
        })}
        <rect className={styles.platformBar} x="24" y="162" width="342" height="74" rx="12" filter="url(#story-shadow)" />
        <text x="38" y="181" className={`${styles.platformKicker} ${styles.compactTag}`}>{platform.kicker.toUpperCase()}</text>
        <text x="38" y="204" className={styles.compactPlatform}>{platform.title}</text>
        <text x="38" y="222" className={styles.compactCode}>{platform.parts}</text>
        <rect className={styles.hereBadge} x="262" y="172" width="92" height="18" rx="9" />
        <text x="308" y="184" {...LABEL_PROPS} className={`${styles.hereText} ${styles.compactTag}`}>{platform.here.toUpperCase()}</text>
        <rect className={styles.dataBar} x="24" y="246" width="342" height="42" rx="10" />
        <text x="38" y="263" className={`${styles.dataLabel} ${styles.compactTag}`}>{data.label.toUpperCase()}</text>
        <text x="38" y="278" className={styles.compactCode}>{data.line}</text>
      </SceneFrame>
    </>
  );
}

export function LearnScene({ progress = 1 }: { progress?: number }) {
  const spread = (1 - progress) * 34;
  const layers = [
    { y: 130, title: 'Agent runtime', subtitle: 'REASON · PLAN · ACT', label: '01 / ACT', labelY: 260, tone: 'learn' },
    { y: 310, title: 'Gateways + identity', subtitle: 'MODELS · TOOLS · TRUST', label: '02 / CONNECT', labelY: 440, tone: 'default' },
    { y: 490, title: 'Policy + telemetry', subtitle: 'DECIDE · TRACE · EXPLAIN', label: '03 / CONTROL', labelY: 620, tone: 'violet' },
  ];
  return (
    <SceneFrame>
      <rect className={styles.infoPanel} x="294" y="20" width="412" height="65" rx="13" />
      <text x="320" y="47" className={styles.sceneLabel}>THE PLATFORM</text>
      <text x="320" y="70" className={styles.code}>runtime · gateways · identity · policy</text>
      <path className={styles.accentStroke} d="M500 85V126" strokeDasharray="3 5" />
      {layers.map((layer, index) => {
        const offset = index === 0 ? -spread : index === 2 ? spread : spread * .15;
        return (
          <g key={layer.title} className={styles[`layer-${layer.tone}`]} transform={`translate(0 ${offset})`}>
            <path className={styles.layerTop} d={`M500 ${layer.y}L770 ${layer.y + 125}L500 ${layer.y + 250}L230 ${layer.y + 125}Z`} />
            <path className={styles.layerEdge} d={`M230 ${layer.y + 125}V${layer.y + 151}L500 ${layer.y + 276}L770 ${layer.y + 151}V${layer.y + 125}L500 ${layer.y + 250}Z`} />
            <text x="500" y={layer.y + 124} {...LABEL_PROPS} className={styles.layerTitle}>{layer.title}</text>
            <text x="500" y={layer.y + 151} {...LABEL_PROPS} className={styles.cardDetail}>{layer.subtitle}</text>
            <text x="810" y={layer.labelY} className={styles.sceneLabel}>{layer.label}</text>
          </g>
        );
      })}
    </SceneFrame>
  );
}

export function BuildScene() {
  return (
    <SceneFrame>
      <rect className={styles.workflowPanel} x="315" y="35" width="370" height="64" rx="13" />
      <text x="339" y="61" className={styles.sceneLabel}>SHARED CAPABILITIES</text>
      <text x="339" y="84" className={styles.code}>runtime · gateways · identity · policy</text>
      <path className={styles.greenStrokeMuted} d="M500 99V152H175V310" strokeDasharray="4 6" />
      <path className={styles.greenStroke} d="M230 375H865" strokeWidth="2" />
      <path className={styles.greenStroke} d="M735 440V545" strokeWidth="1.5" />
      <circle className={styles.greenFill} cx="440" cy="375" r="5" {...GLOW_PROPS} />
      <Card x={55} y={310} width={175} height={130} title="Agent" subtitle="INPUT" detail="template" tone="green" />
      <Card x={340} y={285} width={200} height={180} title="AgentCore" subtitle="REASON + ACT" detail="runtime: managed" tone="green" />
      <Card x={645} y={310} width={180} height={130} title="Tool Gateway" subtitle="MCP · CATALOGUE" detail="connected" tone="green" />
      <Card x={865} y={310} width={120} height={130} title="Agent" subtitle="OUTPUT" detail="ready" tone="green" />
      <Card x={645} y={545} width={180} height={92} title="Registry" subtitle="AGENTS · SERVERS" tone="green" />
      <text x="500" y="708" {...LABEL_PROPS} className={styles.sceneLabel}>BUILD AND SHIP AGENTS ON A VISUAL CANVAS</text>
    </SceneFrame>
  );
}

export function GovernScene({ progress = 1 }: { progress?: number }) {
  const resolved = progress > .55;
  const traceOpacity = Math.min(1, Math.max(0, (progress - .5) * 4));
  return (
    <SceneFrame>
      <rect className={styles.governPanel} x="295" y="20" width="410" height="65" rx="13" />
      <text x="320" y="47" className={styles.sceneLabel}>PER-TOOL-CALL AUTHORIZATION</text>
      <text x="320" y="70" className={styles.code}>agent → tool call → policy decision</text>
      <path className={styles.violetStrokeMuted} d="M500 85V135H150V265" strokeDasharray="4 6" />
      <path className={styles.violetStroke} d="M245 375H910" strokeWidth="2" />
      <circle className={styles.violetFill} cx="425" cy="375" r="6" {...GLOW_PROPS} />
      <Card x={45} y={265} width={200} height={220} title="Tool call" subtitle="THE PLATFORM" detail="tools.invoke() · AGENT → MCP" tone="violet" />
      <Card x={315} y={265} width={220} height={220} title="JWT verified" subtitle="01 / IDENTITY" detail="JWT · IDENTITY PROPAGATION" tone="violet" />
      <g filter="url(#story-shadow)">
        <rect className={styles.policyCard} x="605" y="235" width="305" height="280" rx="18" />
        <text x="757" y="278" {...LABEL_PROPS} className={styles.sceneLabel}>02 / CEDAR POLICY</text>
        <text x="638" y="329" className={styles.codeMuted}>permit(</text>
        <text x="661" y="359" className={styles.code}>principal,</text>
        <text x="661" y="389" className={styles.code}>Action::&quot;invoke&quot;,</text>
        <text x="661" y="419" className={styles.code}>resource</text>
        <text x="638" y="449" className={styles.codeMuted}>) when {'{ principal.isAuthorized }'};</text>
        <rect className={resolved ? styles.permitBadge : styles.evaluatingBadge} x="662" y="468" width="191" height="31" rx="15.5" />
        <text x="757" y="489" {...LABEL_PROPS} className={resolved ? styles.permitText : styles.evaluatingText}>{resolved ? 'PERMITTED' : 'EVALUATING'}</text>
      </g>
      <g className={styles.trace} opacity={traceOpacity} transform={`translate(0 ${(1 - traceOpacity) * 20})`}>
        <rect x="120" y="575" width="760" height="104" rx="15" />
        <circle className={styles.greenFill} cx="153" cy="610" r="5" {...GLOW_PROPS} />
        <text x="174" y="615" className={styles.traceLabel}>AUTHORIZED → TOOL INVOKED → AUDIT RECORDED</text>
        <text x="153" y="651" className={styles.traceCode}>principal=agent  action=invoke  decision=permit</text>
      </g>
      <text x="500" y="723" {...LABEL_PROPS} className={styles.sceneLabel}>{resolved ? 'PER-TOOL-CALL AUTHORIZATION. A COMPLETE AUDIT TRAIL.' : 'IDENTITY AND POLICY TRAVEL WITH THE CALL'}</text>
    </SceneFrame>
  );
}

export function ScaleScene() {
  return (
    <SceneFrame>
      <rect className={styles.accountPanel} x="300" y="42" width="400" height="102" rx="17" filter="url(#story-shadow)" />
      <text x="500" y="79" {...LABEL_PROPS} className={styles.sceneLabel}>PLATFORM ACCOUNT</text>
      <text x="500" y="113" {...LABEL_PROPS} className={styles.accountTitle}>Gateways · identity · policy</text>
      <g className={styles.accountLinks} strokeWidth="1.5"><path d="M500 144V235L180 340M500 144V235V340M500 144V235L820 340" /></g>
      <circle className={styles.accentFill} cx="500" cy="235" r="6" {...GLOW_PROPS} />
      {[{ x: 35, label: 'ALPHA', detail: 'runtime=AgentCore' }, { x: 355, label: 'BETA', detail: 'tools=registry' }, { x: 675, label: 'GAMMA', detail: 'telemetry=connected' }].map(({ x, label, detail }) => (
        <g key={label} filter="url(#story-shadow)">
          <rect className={styles.workstreamCard} x={x} y="340" width="290" height="176" rx="17" />
          <text x={x + 145} y="378" {...LABEL_PROPS} className={styles.sceneLabel}>WORKSTREAM / {label}</text>
          <text x={x + 145} y="424" {...LABEL_PROPS} className={styles.workstreamTitle}>Agent workloads</text>
          <text x={x + 145} y="454" {...LABEL_PROPS} className={styles.code}>{detail}</text>
          <text x={x + 145} y="490" {...LABEL_PROPS} className={styles.inherited}>INHERITED CONTROLS ✓</text>
        </g>
      ))}
      <rect className={styles.contractPanel} x="155" y="585" width="690" height="82" rx="14" />
      <text x="500" y="618" {...LABEL_PROPS} className={styles.sceneLabel}>ONE CONTRACT · MANY INDEPENDENT TEAMS</text>
      <text x="500" y="647" {...LABEL_PROPS} className={styles.code}>identity=verified  policy=inherited  telemetry=connected</text>
    </SceneFrame>
  );
}

export function StoryScene({ stage, progress }: { stage: JourneyStage | 'intro'; progress: number }) {
  return (
    <div className={styles.scenes} data-scene={stage}>
      <SceneDefs />
      <div className={styles.sceneLayer} data-active={stage === 'intro'}><IntroScene /></div>
      <div className={styles.sceneLayer} data-active={stage === 'learn'}><LearnScene progress={progress} /></div>
      <div className={styles.sceneLayer} data-active={stage === 'build'}><BuildScene /></div>
      <div className={styles.sceneLayer} data-active={stage === 'govern'}><GovernScene progress={progress} /></div>
      <div className={styles.sceneLayer} data-active={stage === 'scale'}><ScaleScene /></div>
    </div>
  );
}
