Sheba-X – Web Scraping Test Task (Real Estate)
Overview
 This is a test task to evaluate your approach to building or improving a scalable web scraping system.
You are given a CSV containing ~50 real estate agency websites (domains).
 Your goal is to extract property listings data from these sites in a structured and reliable way.

Important Context
This is part of a large-scale project (55k+ domains)
Focus is on:
Scalability
Speed (runtime optimization)
Data quality
Many sites share similar structures → reuse logic where possible
Do NOT treat each site manually one-by-one

Your Task
Build or improve a scraper that:
Takes a CSV of domains as input
Visits each website
Extracts property listings
Outputs structured data

Output Requirements
1. Listings CSV
One row per property listing
Required fields:
reference_id
price
property_type
location
surface_area
rooms
bedrooms
agency_name
agent_name
phone_number
email
coordinates
dpe_rating
source_url
source_domain

2. Error Log CSV
For any domain that fails or has no listings:
domain
status
reason
Example reasons:
no_website
no_listings_found
site_not_reachable
blocked_403
dynamic_js_required
parsing_failed

Approach Options
You can choose one:
Option 1: Build your own solution from scratch
 Option 2: Improve/refactor existing code (focus on speed + accuracy)

Key Expectations
Handle multiple sites efficiently
Avoid scraping one site at a time manually
Reuse patterns across similar websites
Optimize runtime (current bottleneck)
Ensure clean and consistent data
Avoid invalid pages (CSS, homepage, non-listing pages)
Deduplicate listings per site

Evaluation Criteria
We will evaluate based on:
Code quality and structure
Runtime performance
Data accuracy and completeness
Handling of edge cases
Scalability of solution

Goal
We are not expecting perfection.
We are looking for:
A solid approach
Good engineering decisions
Ability to scale this to thousands of sites

Next Step
If your solution is strong, we will continue with:
Larger datasets
Ongoing part-time collaboration on this and other projects.
