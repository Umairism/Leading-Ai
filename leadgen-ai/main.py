"""
Main CLI entry point for LeadGen AI system.
Provides command-line interface for running the pipeline.
"""

import sys
import logging
from pathlib import Path
from datetime import datetime

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from config.settings import Config

# Ensure all directories exist before anything else
Config.ensure_directories()

# Setup logging (after directories are created)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(Config.LOGS_DIR / 'leadgen.log'),
        logging.StreamHandler()
    ]
)

logger = logging.getLogger(__name__)

# Now import database (which may auto-initialize)
from database.connection import Database
from database.repository import LeadRepository, AuditRepository, OutreachRepository
from scraper.hotfrog_scraper import HotfrogScraper
from scraper.test_lead_generator import TestLeadGenerator

# Initialize database explicitly
Database.initialize()

# Lazy imports for heavy modules (only loaded when needed)
def _get_orchestrator():
    from pipeline.orchestrator import PipelineOrchestrator
    return PipelineOrchestrator()

def _get_analyzer():
    from audit.website_analyzer import WebsiteAnalyzer
    return WebsiteAnalyzer()

def _get_scorer():
    from audit.lead_scorer import LeadScorer
    return LeadScorer


def _get_real_estate_scraper(strategy: str = 'auto'):
    from scraper.real_estate_v2 import RealEstateV2Scraper
    return RealEstateV2Scraper(strategy=strategy)


def _default_real_estate_output_paths() -> tuple[str, str]:
    output_dir = Config.OUTPUT_DIR
    return (
        str(output_dir / 'real_estate_listings.csv'),
        str(output_dir / 'real_estate_errors.csv'),
    )


def test_scraper():
    """Test the scraper functionality."""
    logger.info("=== Testing Lead Generation (Sample Data) ===")
    
    # For MVP testing, use sample data instead of live scraping
    # This lets us test the full pipeline without website dependencies
    logger.info("Generating 5 sample leads for testing...")
    leads = TestLeadGenerator.generate(count=5)
    
    logger.info(f"\n{'='*60}")
    logger.info(f"Generated {len(leads)} test leads")
    logger.info(f"{'='*60}\n")
    
    for i, lead in enumerate(leads, 1):
        logger.info(f"\nLead {i}:")
        logger.info(f"  Business: {lead.get('business_name')}")
        logger.info(f"  Website: {lead.get('website_url')}")
        logger.info(f"  Phone: {lead.get('phone', 'N/A')}")
        logger.info(f"  Location: {lead.get('location', 'N/A')}")
        logger.info(f"  Industry: {lead.get('industry', 'N/A')}")
    
    return leads


def test_real_scraper():
    """Test the real Hotfrog scraper (use with caution)."""
    logger.info("=== Testing Hotfrog Scraper (Live) ===")
    logger.warning("Note: This scraper needs adjustment for current Hotfrog structure")
    
    scraper = HotfrogScraper()
    
    # Test with small limit
    leads = scraper.scrape(limit=5, location="us", category="restaurant")
    
    logger.info(f"\n{'='*60}")
    logger.info(f"Scraped {len(leads)} leads")
    logger.info(f"{'='*60}\n")
    
    for i, lead in enumerate(leads, 1):
        logger.info(f"\nLead {i}:")
        logger.info(f"  Business: {lead.get('business_name')}")
        logger.info(f"  Website: {lead.get('website_url')}")
        logger.info(f"  Phone: {lead.get('phone', 'N/A')}")
        logger.info(f"  Location: {lead.get('location', 'N/A')}")
    
    return leads


def save_leads_to_db(leads):
    """Save scraped leads to database."""
    logger.info("\n=== Saving Leads to Database ===")
    
    saved_count = 0
    duplicate_count = 0
    
    for lead in leads:
        website = lead.get('website_url')
        
        # Check if lead already exists
        if LeadRepository.exists(website):
            logger.info(f"Duplicate lead (skipping): {lead.get('business_name')}")
            duplicate_count += 1
            continue
        
        # Create new lead
        try:
            LeadRepository.create(
                business_name=lead.get('business_name'),
                website_url=website,
                phone=lead.get('phone'),
                email=lead.get('email'),
                industry=lead.get('industry'),
                location=lead.get('location'),
                source=lead.get('source')
            )
            saved_count += 1
            logger.info(f"Saved: {lead.get('business_name')}")
        except Exception as e:
            logger.error(f"Error saving lead {lead.get('business_name')}: {e}")
    
    logger.info(f"\n{'='*60}")
    logger.info(f"Saved: {saved_count} leads")
    logger.info(f"Duplicates: {duplicate_count} leads")
    logger.info(f"{'='*60}\n")


def show_stats():
    """Show database statistics."""
    logger.info("\n=== Database Statistics ===")
    
    all_leads = LeadRepository.get_all()
    leads_today = LeadRepository.count_today()
    leads_without_audit = LeadRepository.get_without_audit()
    pending_outreach = OutreachRepository.get_pending()
    sent_today = OutreachRepository.count_sent_today()
    
    logger.info(f"Total leads:         {len(all_leads)}")
    logger.info(f"Leads today:         {leads_today}")
    logger.info(f"Pending audit:       {len(leads_without_audit)}")
    logger.info(f"Pending outreach:    {len(pending_outreach)}")
    logger.info(f"Emails sent today:   {sent_today}")


def run_audit(limit: int = 10):
    """Run website audits on unaudited leads."""
    orchestrator = _get_orchestrator()
    results = orchestrator.run_audits(limit=limit)
    return results


def run_score(limit: int = 20):
    """Score audited leads and display results."""
    orchestrator = _get_orchestrator()
    results = orchestrator.run_scoring(limit=limit)
    
    if results:
        LeadScorer = _get_scorer()
        # Show detailed report for top lead
        top = results[0]
        audit_record = AuditRepository.get_by_lead(top['lead_id'])
        if audit_record:
            raw = audit_record.raw_data or {}
            audit_dict = {
                'performance_score': audit_record.performance_score,
                'seo_score': audit_record.seo_score,
                'accessibility_score': audit_record.accessibility_score,
                'mobile_friendly': audit_record.mobile_friendly,
                'major_issues': audit_record.major_issues or [],
                'ssl_valid': raw.get('ssl_valid', False),
                'load_time_ms': raw.get('load_time_ms'),
                'has_title': raw.get('has_title', False),
                'has_meta_description': raw.get('has_meta_description', False),
                'has_viewport': raw.get('has_viewport', False),
                'has_og_tags': raw.get('has_og_tags', False),
                'has_favicon': raw.get('has_favicon', False),
            }
            scoring = LeadScorer.score(audit_dict)
            print(LeadScorer.format_report(scoring, audit_dict))
    
    return results


def run_generate(limit: int = 10):
    """Generate outreach emails for scored leads."""
    orchestrator = _get_orchestrator()
    results = orchestrator.run_generation(limit=limit)
    return results


def run_pipeline(audit_limit: int = 10, generate_limit: int = 10):
    """Run the full pipeline: audit → score → generate → export."""
    orchestrator = _get_orchestrator()
    summary = orchestrator.run_all(
        audit_limit=audit_limit,
        generate_limit=generate_limit,
        export=True
    )
    return summary


def run_export():
    """Export pending outreach to CSV."""
    orchestrator = _get_orchestrator()
    filepath = orchestrator.export_results()
    if filepath:
        logger.info(f"Export saved to: {filepath}")
    else:
        logger.info("Nothing to export.")


def preview_outreach(lead_id: int):
    """Preview outreach for a specific lead."""
    from ai.outreach_generator import OutreachGenerator
    generator = OutreachGenerator()
    output = generator.preview(lead_id)
    if output:
        print(output)
    else:
        logger.error(f"Could not generate preview for lead {lead_id}")


def run_real_estate_scrape(input_csv: str, listings_csv: str = None, errors_csv: str = None, domain_column: str = None, max_workers: int = 8, strategy: str = 'auto'):
    """Run the CSV-driven real-estate scraper and write both required outputs."""
    started_at = datetime.now()
    if not listings_csv or not errors_csv:
        default_listings_csv, default_errors_csv = _default_real_estate_output_paths()
        listings_csv = listings_csv or default_listings_csv
        errors_csv = errors_csv or default_errors_csv

    run_log_path = Config.LOGS_DIR / f"real_estate_scrape_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    run_handler = logging.FileHandler(run_log_path)
    run_handler.setLevel(logging.INFO)
    run_handler.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))

    root_logger = logging.getLogger()
    root_logger.addHandler(run_handler)
    logger.info("=" * 80)
    logger.info("REAL ESTATE SCRAPER V2 RUN")
    logger.info("=" * 80)
    logger.info(f"Start time:        {started_at.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"Input CSV:         {input_csv}")
    logger.info(f"Listings CSV:      {listings_csv}")
    logger.info(f"Errors CSV:        {errors_csv}")
    logger.info(f"Strategy:          {strategy}")
    logger.info(f"Worker count:      {max_workers}")
    logger.info("Modules:           patterns + playwright fallback")
    logger.info("Complexity:        O(D x P) where D = domains and P = capped candidate pages per site")
    logger.info(f"Detailed scrape log: {run_log_path}")
    logger.info("=" * 80)

    scraper = _get_real_estate_scraper(strategy=strategy)
    try:
        summary = scraper.scrape_domains_csv(
            input_csv=input_csv,
            listings_csv=listings_csv,
            errors_csv=errors_csv,
            domain_column=domain_column,
            max_workers=max_workers,
            strategy=strategy,
        )
        logger.info(f"Listings CSV: {listings_csv}")
        logger.info(f"Error CSV:    {errors_csv}")
        logger.info(f"Summary:      {summary}")
        logger.info(f"Elapsed:      {(datetime.now() - started_at).total_seconds():.1f}s")
        logger.info(f"Run log saved to: {run_log_path}")
        return summary
    finally:
        root_logger.removeHandler(run_handler)
        run_handler.close()


def main():
    """Main CLI entry point."""
    logger.info("\n" + "="*60)
    logger.info("LeadGen AI - MVP System")
    logger.info("="*60 + "\n")
    
    # Check if .env file exists
    env_file = Path(__file__).parent / 'config' / '.env'
    if not env_file.exists():
        logger.warning("No .env file found.")
        logger.info("Creating .env from template...")
        
        example_file = Path(__file__).parent / 'config' / '.env.example'
        if example_file.exists():
            import shutil
            shutil.copy(example_file, env_file)
            logger.info(f"Created {env_file}")
            logger.info("Please edit config/.env with your API keys before running.")
            return
    
    # Parse command
    if len(sys.argv) < 2:
        print_usage()
        return
    
    command = sys.argv[1].lower()
    
    try:
        if command == 'test-scraper':
            leads = test_scraper()
            if leads and input("\nSave these leads to database? (y/n): ").lower() == 'y':
                save_leads_to_db(leads)
        
        elif command == 'test-real-scraper':
            leads = test_real_scraper()
            if leads and input("\nSave these leads to database? (y/n): ").lower() == 'y':
                save_leads_to_db(leads)
        
        elif command == 'scrape':
            limit = int(sys.argv[2]) if len(sys.argv) > 2 else 20
            location = sys.argv[3] if len(sys.argv) > 3 else "us"
            category = sys.argv[4] if len(sys.argv) > 4 else "restaurant"
            
            scraper = HotfrogScraper()
            leads = scraper.scrape(limit=limit, location=location, category=category)
            save_leads_to_db(leads)

        elif command == 'scrape-real-estate':
            if len(sys.argv) < 3:
                logger.error("Usage: python main.py scrape-real-estate <input_csv> [listings_csv] [errors_csv] [--domain-column name] [--max-workers n] [--engine auto|patterns|playwright]")
                return

            input_csv = sys.argv[2]
            listings_csv = None
            errors_csv = None

            domain_column = None
            max_workers = 8
            strategy = 'auto'
            positional_paths: list[str] = []
            i = 3
            while i < len(sys.argv):
                flag = sys.argv[i].lstrip('-').lower()
                if flag == 'domain-column' and i + 1 < len(sys.argv):
                    domain_column = sys.argv[i + 1]
                    i += 2
                    continue
                if flag == 'max-workers' and i + 1 < len(sys.argv):
                    max_workers = int(sys.argv[i + 1])
                    i += 2
                    continue
                if flag in ('engine', 'strategy') and i + 1 < len(sys.argv):
                    strategy = sys.argv[i + 1].lower()
                    i += 2
                    continue
                if not sys.argv[i].startswith('--'):
                    positional_paths.append(sys.argv[i])
                i += 1

            if positional_paths:
                listings_csv = positional_paths[0]
            if len(positional_paths) > 1:
                errors_csv = positional_paths[1]

            run_real_estate_scrape(
                input_csv=input_csv,
                listings_csv=listings_csv,
                errors_csv=errors_csv,
                domain_column=domain_column,
                max_workers=max_workers,
                strategy=strategy,
            )
        
        elif command == 'stats':
            show_stats()
        
        elif command == 'list-leads':
            limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10
            leads = LeadRepository.get_all(limit=limit)
            
            logger.info(f"\n=== Recent Leads (Last {limit}) ===\n")
            for lead in leads:
                # Check audit status
                audit = AuditRepository.get_by_lead(lead.id)
                audit_status = f"✓ Audited (Perf: {audit.performance_score})" if audit else "⏳ Pending audit"
                
                logger.info(f"{lead.business_name}")
                logger.info(f"  Website:  {lead.website_url}")
                logger.info(f"  Industry: {lead.industry or 'N/A'}")
                logger.info(f"  Source:   {lead.source}")
                logger.info(f"  Audit:    {audit_status}")
                logger.info(f"  Created:  {lead.created_at}\n")
        
        elif command == 'audit':
            limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10
            run_audit(limit)
        
        elif command == 'score':
            limit = int(sys.argv[2]) if len(sys.argv) > 2 else 20
            run_score(limit)
        
        elif command == 'generate':
            limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10
            run_generate(limit)
        
        elif command == 'run-all':
            audit_limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10
            gen_limit = int(sys.argv[3]) if len(sys.argv) > 3 else 10
            run_pipeline(audit_limit, gen_limit)
        
        elif command == 'export':
            run_export()
        
        elif command == 'preview':
            if len(sys.argv) < 3:
                logger.error("Usage: python main.py preview <lead_id>")
                return
            lead_id = int(sys.argv[2])
            preview_outreach(lead_id)
        
        elif command == 'audit-report':
            from audit.report_generator import AuditReportGenerator
            reporter = AuditReportGenerator()
            if len(sys.argv) < 3:
                reporter.print_all_reports()
            else:
                lead_id = int(sys.argv[2])
                reporter.print_report(lead_id)

        elif command == 'audit-export':
            from audit.report_generator import AuditReportGenerator
            reporter = AuditReportGenerator()
            if len(sys.argv) >= 3:
                lead_id = int(sys.argv[2])
                path = reporter.export_html(lead_id)
                if path:
                    logger.info(f"Report saved: {path}")
            else:
                paths = reporter.export_all_html()
                logger.info(f"Exported {len(paths)} audit reports to data/reports/")

        elif command == 'import-csv':
            if len(sys.argv) < 3:
                logger.error("Usage: python main.py import-csv <path_to_csv>")
                logger.info("       python main.py import-csv --template   (generate sample CSV)")
                return
            arg = sys.argv[2]
            from utils.csv_importer import LeadImporter
            if arg == '--template':
                path = LeadImporter.generate_template()
                logger.info(f"Sample template created at: {path}")
                logger.info("Edit that file with your leads, then run:")
                logger.info(f"  python main.py import-csv {path}")
            else:
                LeadImporter.import_csv(arg)

        elif command == 'add-lead':
            if len(sys.argv) < 4:
                logger.error('Usage: python main.py add-lead "Business Name" "https://website.com" [options]')
                logger.info('Options:')
                logger.info('  --email    "email@example.com"')
                logger.info('  --phone    "555-123-4567"')
                logger.info('  --industry "restaurant"')
                logger.info('  --location "City, ST"')
                return

            biz_name = sys.argv[2]
            website  = sys.argv[3]

            # Parse optional flags
            extras = {}
            i = 4
            while i < len(sys.argv) - 1:
                flag = sys.argv[i].lstrip('-').lower()
                val  = sys.argv[i + 1]
                if flag in ('email', 'phone', 'industry', 'location'):
                    extras[flag] = val
                i += 2

            # URL cleanup
            if not website.startswith(('http://', 'https://')):
                website = 'https://' + website

            if LeadRepository.exists(website):
                logger.warning(f"Lead already exists for {website}")
                return

            lead = LeadRepository.create(
                business_name=biz_name,
                website_url=website,
                source='manual_add',
                **extras
            )
            logger.info(f"✓ Lead #{lead.id} created: {biz_name} — {website}")

        elif command == 'test-smtp':
            from outreach.email_sender import EmailSender
            sender = EmailSender()
            sender.test_connection()
        
        elif command == 'send':
            from outreach.email_sender import EmailSender
            sender = EmailSender()
            limit = int(sys.argv[2]) if len(sys.argv) > 2 else 5
            sender.send_batch(limit=limit)
        
        elif command == 'send-one':
            if len(sys.argv) < 3:
                logger.error("Usage: python main.py send-one <outreach_id>")
                return
            from outreach.email_sender import EmailSender
            sender = EmailSender()
            outreach_id = int(sys.argv[2])
            sender.send_one(outreach_id)
        
        elif command == 'conversion-stats':
            stats = OutreachRepository.get_conversion_stats()
            logger.info("\n=== Conversion Funnel ===")
            for k, v in stats.items():
                logger.info(f"  {k}: {v}")
        
        else:
            print_usage()
    
    except KeyboardInterrupt:
        logger.info("\n\nOperation cancelled by user")
    except Exception as e:
        logger.error(f"Error: {e}", exc_info=True)


def print_usage():
    """Print CLI usage information."""
    usage = """
Usage: python main.py <command> [options]

── Data Collection ──
  test-scraper              Generate 5 sample leads for testing
  scrape [limit] [loc] [cat]  Scrape leads from Hotfrog
    scrape-real-estate <input_csv> <listings_csv> <errors_csv>
                                Scrape real-estate domains and write listings/errors CSVs
                                Add --engine auto|patterns|playwright to choose the module
  add-lead "Name" "URL" [--email X --phone X --industry X --location X]
                            Manually add a single lead
  import-csv <file.csv>     Bulk-import leads from a CSV file
  import-csv --template     Generate a sample CSV template

── Intelligence Layer ──
  audit [limit]             Run website audits on unaudited leads
  score [limit]             Score audited leads (HOT/WARM/COLD/SKIP)
  generate [limit]          Generate outreach emails via AI

── Full Pipeline ──
  run-all [audit_limit] [gen_limit]
                            Run everything: audit → score → generate → export

── Output & Review ──
  stats                     Show database statistics
  list-leads [limit]        List recent leads with audit status
  export                    Export pending outreach to CSV
  preview <lead_id>         Preview outreach for a specific lead
  audit-report [lead_id]    View audit report (all leads or specific)
  audit-export [lead_id]    Export audit as professional HTML report

── Email Sending ──
  test-smtp                 Test SMTP connection (no email sent)
  send [limit]              Send pending outreach emails (default: 5)
  send-one <outreach_id>    Send a single outreach email by ID
  conversion-stats          Show conversion funnel metrics

Examples:
  python main.py test-scraper        # Create sample leads
  python main.py add-lead "Joe's Diner" "https://joesdiner.com" --industry restaurant
  python main.py import-csv leads.csv  # Bulk-import from CSV
  python main.py import-csv --template # Get a sample CSV to fill in
  python main.py audit 5             # Audit 5 websites
  python main.py score               # Score all audited leads
  python main.py generate 3          # Generate 3 outreach emails
  python main.py run-all 5 5         # Full pipeline (5 audits, 5 emails)
    python main.py scrape-real-estate domains.csv listings.csv errors.csv
    python main.py scrape-real-estate domains.csv listings.csv errors.csv --engine auto
  python main.py preview 1           # Preview outreach for lead #1
  python main.py export              # Export results to CSV
  python main.py send 5              # Send 5 pending emails

Setup:
  1. pip install -r requirements.txt
  2. Copy config/.env.example to config/.env
  3. Add your API keys to config/.env
  4. python main.py test-scraper   → then audit → score → generate
"""
    print(usage)


if __name__ == '__main__':
    main()
