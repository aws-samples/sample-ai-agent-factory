import { Link } from 'react-router-dom';
import { Callout } from '../../components/Callout';
import { CodeBlock } from '../../components/CodeBlock';
import { FactsTable } from '../../components/FactsTable';
import { PageHeader } from '../../components/PageHeader';
import { PageMeta } from '../../components/PageMeta';
import { Section } from '../../components/Section';
import { SourceLink } from '../../components/SourceLink';
import { Sources } from '../../components/Sources';
import { projects } from '../../content/data';
import { FACT_LABELS, getFacts } from '../../content/facts';
import { getQuickstarts } from '../../content/quickstarts';
import { PATHS, projectPath } from '../../paths';
import { COST_CONTROLS_ID, COST_LAYERS_ID, CostControlsSection, CostLayersSection } from './CostSections';
import { JumpLinks, ProjectBadge, SmallSource, StartNav } from './shared';
import styles from './start.module.css';

const ROOT_COSTS = { file: 'README.md', heading: 'Costs' };

export function CostsAndCleanupPage() {
  return (
    <>
      <PageMeta
        title="Costs and cleanup"
        description="Where cost sits when a platform is shared, each Agentic AI Factory project's cost controls, what each costs to run as far as its README says, how to tear it down, and what its documents say stays behind, with source links."
      />
      <PageHeader
        eyebrow="Start"
        title="Costs and cleanup"
        lead="What each of the four samples for agentic AI on Amazon Bedrock and Amazon Bedrock AgentCore costs to run, as far as its documentation says, how to tear it down afterwards, and what its documents say stays in the account. Where a project publishes no figure, this page says so instead of guessing."
      />
      <div className="container">
        <StartNav />

        <Callout kind="warning" title="Every project deploys real, billable AWS resources">
          <p>
            All four projects deploy real, billable AWS resources and every project invokes Amazon Bedrock models. Costs
            accrue while resources exist, whether or not you are using them. Tear down when you finish, using each
            project&apos;s cleanup commands below. <SmallSource source={ROOT_COSTS} context="the cost notice" />
          </p>
        </Callout>

        <JumpLinks
          label="On this page"
          lead="Jump to:"
          items={[
            { id: COST_LAYERS_ID, label: 'Where cost sits' },
            { id: COST_CONTROLS_ID, label: 'Cost controls' },
            ...projects.map((project) => ({
              id: project.id,
              label: project.shortName,
            })),
          ]}
        />

        <CostLayersSection />
        <CostControlsSection />

        {projects.map((project) => {
          const facts = getFacts(project.id);
          const quickstarts = getQuickstarts(project.id);
          return (
            <Section key={project.id} id={project.id} title={project.name} badge={<ProjectBadge project={project} />}>
              <FactsTable
                caption={`${project.shortName}: cost and teardown`}
                rows={[
                  { label: FACT_LABELS.cost, fact: facts.cost },
                  { label: FACT_LABELS.teardown, fact: facts.teardown },
                ]}
              />
              {quickstarts.map((quickstart) => (
                <div key={quickstart.id} className={styles.subSection}>
                  <h3>{quickstarts.length > 1 ? `Teardown: ${quickstart.name}` : 'Teardown'}</h3>
                  <p>
                    {quickstart.teardown.text}{' '}
                    <SmallSource source={quickstart.teardown.source} context={`teardown: ${quickstart.name}`} />
                  </p>
                  {quickstart.teardown.command && <CodeBlock code={quickstart.teardown.command} language="bash" />}
                  {quickstart.teardown.remains && (
                    <p>
                      <strong>What stays behind:</strong> {quickstart.teardown.remains.text}{' '}
                      <Sources inline sources={quickstart.teardown.remains.sources} />
                    </p>
                  )}
                </div>
              ))}
              <p className={styles.meta}>
                More: <Link to={projectPath(project.id)}>{project.shortName} project page</Link>,{' '}
                <Link to={`${PATHS.start}#${project.id}`}>first ten minutes with {project.shortName}</Link>, and the{' '}
                <SourceLink source={facts.teardown.source ?? project.sources.features}>README</SourceLink>.
              </p>
            </Section>
          );
        })}
      </div>
    </>
  );
}
