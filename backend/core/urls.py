from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from . import views
from .views import account_notifications as account_notifications_views, dashboard as dashboard_views
from .views import company_extras as company_extras_views
from .views import forums as forums_views
from .views import saved_views as saved_views_views

# Create router for ViewSets
router = DefaultRouter()
router.register(r'companies', views.CompanyViewSet, basename='company')
router.register(r'projects', views.ProjectViewSet, basename='project')
router.register(r'resources', views.ResourceEstimateViewSet, basename='resource')
router.register(r'financings', views.FinancingViewSet, basename='financing')
router.register(r'events', views.SpeakerEventViewSet, basename='event')
router.register(r'event-questions', views.EventQuestionViewSet, basename='event-question')
router.register(r'event-reactions', views.EventReactionViewSet, basename='event-reaction')

# Financial Hub ViewSets
router.register(r'education/modules', views.EducationalModuleViewSet, basename='educational-module')
router.register(r'education/completions', views.ModuleCompletionViewSet, basename='module-completion')
router.register(r'qualifications', views.AccreditedInvestorQualificationViewSet, basename='qualification')
router.register(r'agreements', views.SubscriptionAgreementViewSet, basename='agreement')
router.register(r'investments/transactions', views.InvestmentTransactionViewSet, basename='transaction')
router.register(r'investments/aggregates', views.FinancingAggregateViewSet, basename='aggregate')
router.register(r'investments/payment-instructions', views.PaymentInstructionViewSet, basename='payment-instruction')
router.register(r'drs/documents', views.DRSDocumentViewSet, basename='drs-document')

# Property Exchange ViewSets
router.register(r'properties/prospectors', views.ProspectorProfileViewSet, basename='prospector-profile')
router.register(r'properties/listings', views.PropertyListingViewSet, basename='property-listing')
router.register(r'properties/media', views.PropertyMediaViewSet, basename='property-media')
router.register(r'properties/inquiries', views.PropertyInquiryViewSet, basename='property-inquiry')
router.register(r'properties/watchlist', views.PropertyWatchlistViewSet, basename='property-watchlist')

# Company Portal ViewSets
router.register(r'company-portal/resources', views.CompanyResourceViewSet, basename='company-resource')
router.register(r'company-portal/events', views.SpeakingEventViewSet, basename='speaking-event')
router.register(r'company-portal/access-requests', views.CompanyAccessRequestViewSet, basename='company-access-request')

# Store ViewSets
router.register(r'store/categories', views.StoreCategoryViewSet, basename='store-category')
router.register(r'store/products', views.StoreProductViewSet, basename='store-product')
router.register(r'store/cart', views.StoreCartViewSet, basename='store-cart')
router.register(r'store/orders', views.StoreOrderViewSet, basename='store-order')
router.register(r'store/shipping-rates', views.StoreShippingRateViewSet, basename='store-shipping-rate')

# Store Admin ViewSets
router.register(r'admin/store/categories', views.StoreAdminCategoryViewSet, basename='admin-store-category')
router.register(r'admin/store/products', views.StoreAdminProductViewSet, basename='admin-store-product')
router.register(r'admin/store/images', views.StoreAdminImageViewSet, basename='admin-store-image')
router.register(r'admin/store/variants', views.StoreAdminVariantViewSet, basename='admin-store-variant')
router.register(r'admin/store/digital-assets', views.StoreAdminDigitalAssetViewSet, basename='admin-store-digital-asset')
router.register(r'admin/store/orders', views.StoreAdminOrderViewSet, basename='admin-store-order')

# Glossary ViewSet (order matters - more specific routes first)
router.register(r'glossary/submissions', views.GlossaryTermSubmissionViewSet, basename='glossary-submission')
router.register(r'glossary', views.GlossaryTermViewSet, basename='glossary')

# News Release Financing Flags ViewSet
router.register(r'news-flags', views.NewsReleaseFlagViewSet, basename='news-flag')

# News Release Technical-Report Flags ViewSet (NI 43-101 / PEA / PFS / DFS / MRE)
router.register(r'news-flags-reports', views.NewsReportFlagViewSet, basename='news-flag-report')

# GPU document-processing queue (superuser review + cancel before processing)
router.register(r'document-queue', views.DocumentQueueViewSet, basename='document-queue')

# Financial filings: public read-only catalogue, plus the superuser pipeline
# admin (status, hunt states, runs, requeue/reject, hunt-now).
router.register(r'financial-documents', views.FinancialDocumentViewSet, basename='financial-document')
router.register(r'admin/financial-pipeline', views.FinancialPipelineViewSet, basename='financial-pipeline')

# Insider activity (SEDI via TMX Money): superuser pipeline admin — status,
# coverage (companies TMX does not answer for), runs, fetch-now, state edits.
router.register(r'admin/insider-pipeline', views.InsiderPipelineViewSet, basename='insider-pipeline')
router.register(r'admin/news-bodies', views.NewsBodiesViewSet, basename='news-bodies')
router.register(r'admin/socrates-quality', views.SocratesQualityViewSet, basename='socrates-quality')
router.register(r'admin/socrates-costs', views.SocratesCostsViewSet, basename='socrates-costs')

urlpatterns = [
    # Authentication endpoints
    path('auth/register/', views.register_user, name='register_user'),
    path('auth/login/', views.login_user, name='login_user'),
    path('auth/me/', views.get_current_user, name='current_user'),
    # Forgot password: email a one-hour link, then set the new password.
    path('auth/password-reset/', views.request_password_reset, name='password_reset_request'),
    path('auth/password-reset/confirm/', views.confirm_password_reset, name='password_reset_confirm'),
    # Alias for the canonical /api/token/refresh/ (config/urls.py). The
    # frontend called this path for months while it 404'd — kept as an alias
    # so cached bundles keep refreshing across the fix's deploy.
    path('auth/token/refresh/', TokenRefreshView.as_view(), name='token_refresh_alias'),

    # Metals Pricing endpoints
    path('metals/prices/', views.metals_prices, name='metals_prices'),
    path('metals/historical/<str:symbol>/', views.metal_historical, name='metal_historical'),

    # Stock Quote endpoint
    path('companies/<int:company_id>/stock-quote/', views.stock_quote, name='stock_quote'),
    # Insider activity: Prospector feature, teaser below that tier (free in beta).
    path('companies/<int:company_id>/insider-activity/', views.company_insider_activity, name='company_insider_activity'),
    # Profile tabs, same gate: management/board off the company's website,
    # and the financial filings the pipeline catalogued.
    path('companies/<int:company_id>/management/', views.company_management, name='company_management'),
    path('companies/<int:company_id>/financial-statements/', views.company_financial_statements,
         name='company_financial_statements'),
    # Profile extras (core/views/company_extras.py): technical reports on file,
    # MD&A excerpts (same gate as the balance sheet), similar companies, and the
    # project pages' releases and documents plus their sitemap feed.
    path('companies/<int:company_id>/reports/', company_extras_views.company_reports, name='company_reports'),
    path('companies/<int:company_id>/mda/', company_extras_views.company_mda, name='company_mda'),
    path('companies/<int:company_id>/similar/', company_extras_views.company_similar, name='company_similar'),
    path('companies/<int:company_id>/projects/<int:project_id>/disclosures/',
         company_extras_views.project_disclosures, name='project_disclosures'),
    path('project-pages/', company_extras_views.project_pages, name='project_pages'),
    path('project-owner/<int:project_id>/', company_extras_views.project_owner, name='project_owner'),
    path('insiders/recent/', views.insider_activity_board, name='insider_activity_board'),
    # Insider profile pages (public, indexable): index, sitemap feed, one person.
    path('insiders/people/', views.insider_people_index, name='insider_people_index'),
    path('insiders/people/sitemap/', views.insider_people_sitemap, name='insider_people_sitemap'),
    path('insiders/people/<str:insider_number>/', views.insider_person, name='insider_person'),

    # Investor Tools endpoints
    path('tools/grade-ranker/', views.grade_ranker, name='grade_ranker'),
    path('tools/peer-comparison/', views.peer_comparison, name='peer_comparison'),
    path('tools/financing-flow/', views.financing_flow, name='financing_flow'),
    path('tools/sector-pulse/', views.sector_pulse, name='sector_pulse'),
    path('tools/drill-scanner/', views.drill_scanner, name='drill_scanner'),
    path('tools/catalyst-calendar/', views.catalyst_calendar, name='catalyst_calendar'),
    path('tools/portfolio-xray/', views.portfolio_xray, name='portfolio_xray'),
    path('tools/property-valuation/', views.property_valuation, name='property_valuation'),
    path('tools/stock-comparison/', views.stock_comparison, name='stock_comparison'),
    path('tools/resource-growth/', views.resource_growth, name='resource_growth'),
    path('tools/dilution-tracker/', views.dilution_tracker, name='dilution_tracker'),
    path('tools/unusual-activity/', views.unusual_activity, name='unusual_activity'),
    path('tools/catalyst-impact/', views.catalyst_impact, name='catalyst_impact'),
    path('tools/due-diligence/', views.due_diligence, name='due_diligence'),
    path('tools/metal-correlation/', views.metal_correlation, name='metal_correlation'),
    path('tools/warrant-radar/', views.warrant_radar, name='warrant_radar'),
    path('tools/insider-placements/', views.insider_placements, name='insider_placements'),
    path('tools/liquidity-screener/', views.liquidity_screener, name='liquidity_screener'),
    path('tools/signal-to-noise/', views.signal_to_noise, name='signal_to_noise'),

    # User dashboard - watchlist + daily briefing
    path('watchlist/', views.watchlist_detail, name='watchlist_detail'),
    path('watchlist/toggle/', views.watchlist_toggle, name='watchlist_toggle'),
    path('dashboard/daily-briefing/', views.daily_briefing, name='daily_briefing'),
    path('dashboard/briefing-email/', views.briefing_email_toggle, name='briefing_email_toggle'),
    path('briefing-email/unsubscribe/', views.briefing_email_unsubscribe, name='briefing_email_unsubscribe'),
    path('dashboard/weekly-report-email/', views.weekly_report_email_toggle, name='weekly_report_email_toggle'),
    path('weekly-report-email/unsubscribe/', views.weekly_report_email_unsubscribe, name='weekly_report_email_unsubscribe'),
    path('dashboard/suggestions/', dashboard_views.dashboard_suggestions, name='dashboard_suggestions'),
    path('dashboard/since-last-visit/', dashboard_views.since_last_visit, name='dashboard_since_last_visit'),
    # Public: the briefing over a fixed list, for /daily-briefing (2026-12-02).
    path('dashboard/sample-briefing/', dashboard_views.sample_briefing, name='dashboard_sample_briefing'),
    path('alerts-email/unsubscribe/', dashboard_views.alerts_email_unsubscribe, name='alerts_email_unsubscribe'),
    path('email/unsubscribe/', dashboard_views.all_email_unsubscribe, name='all_email_unsubscribe'),
    path('account/notifications/', account_notifications_views.account_notifications, name='account_notifications'),
    path('account/notifications/preview/', account_notifications_views.account_notifications_preview,
         name='account_notifications_preview'),
    # Saved tool views (core/views/saved_views.py, 2026-12-02)
    path('account/saved-views/', saved_views_views.saved_views, name='saved_views'),
    path('account/saved-views/<int:view_id>/', saved_views_views.saved_view_detail, name='saved_view_detail'),

    # Company Forum Discussion endpoint
    path('companies/<int:company_id>/discussion/', views.get_company_discussion, name='get_company_discussion'),
    # Public read-only preview of the company forum (no auth required)
    path('companies/<int:company_id>/forum-preview/', views.get_company_forum_preview, name='get_company_forum_preview'),
    # The forums' index (/forums, 2026-12-01): most active, search, join = follow
    path('forums/active/', forums_views.forums_active, name='forums_active'),
    path('forums/search/', forums_views.forums_search, name='forums_search'),
    path('forums/<int:company_id>/membership/', forums_views.forum_membership, name='forum_membership'),

    # Claude Chat endpoints
    path('claude/chat/', views.claude_chat, name='claude_chat'),
    path('claude/chat/stream/', views.claude_chat_stream, name='claude_chat_stream'),
    path('claude/tools/', views.available_tools, name='available_tools'),
    path('companies/<int:company_id>/chat/', views.company_chat, name='company_chat'),
    path('companies/<int:company_id>/chat/stream/', views.company_chat_stream, name='company_chat_stream'),

    # Ask Socrates: saved dialogues, the Agora feed, published answers,
    # the question of the day, the glossary term list (core/views/socrates.py)
    path('socrates/dialogues/', views.socrates_dialogues, name='socrates_dialogues'),
    path('socrates/dialogues/<int:dialogue_id>/', views.socrates_dialogue_detail, name='socrates_dialogue_detail'),
    path('socrates/agora/', views.socrates_agora, name='socrates_agora'),
    path('socrates/public/', views.socrates_public_list, name='socrates_public_list'),
    path('socrates/public/<slug:slug>/', views.socrates_public_detail, name='socrates_public_detail'),
    path('socrates/public-slug/<str:ref>/', views.socrates_public_slug, name='socrates_public_slug'),
    path('socrates/question-of-the-day/', views.socrates_question_of_the_day, name='socrates_question_of_the_day'),
    path('socrates/glossary-terms/', views.socrates_glossary_terms, name='socrates_glossary_terms'),
    # Today's count when a surface opens, and the one email a reader at the
    # cap can ask for (core/socrates_cap.py)
    path('socrates/usage/', views.socrates_usage, name='socrates_usage'),
    path('socrates/reminder/', views.socrates_reminder, name='socrates_reminder'),
    path('socrates/unlimited-interest/', views.socrates_unlimited_interest,
         name='socrates_unlimited_interest'),
    # The editor's publishing queue (core/views/socrates_answers.py)
    path('admin/socrates-answers/', views.socrates_answers_queue, name='socrates_answers_queue'),
    path('admin/socrates-answers/<int:dialogue_id>/', views.socrates_answers_detail, name='socrates_answers_detail'),
    path('admin/socrates-answers/<int:dialogue_id>/publish/', views.socrates_answers_publish, name='socrates_answers_publish'),
    path('admin/socrates-answers/<int:dialogue_id>/post-x/', views.socrates_answers_post_x, name='socrates_answers_post_x'),
    # What readers ask: every question, their interests, the gaps, the names
    # not on file and the weekly proposals (core/views/reader_questions.py)
    path('admin/reader-questions/', views.reader_questions_list, name='reader_questions_list'),
    path('admin/reader-questions/interests/', views.reader_questions_interests, name='reader_questions_interests'),
    path('admin/reader-questions/gaps/', views.reader_questions_gaps, name='reader_questions_gaps'),
    path('admin/reader-questions/dialogue/<int:dialogue_id>/ask-publish/', views.reader_questions_ask_publish,
         name='reader_questions_ask_publish'),
    path('admin/reader-questions/<int:turn_id>/', views.reader_questions_transcript, name='reader_questions_transcript'),
    path('admin/company-requests/', views.company_requests_list, name='company_requests_list'),
    path('admin/company-requests/<int:request_id>/', views.company_requests_decide, name='company_requests_decide'),
    path('admin/reader-needs/', views.reader_needs_board, name='reader_needs_board'),
    path('admin/reader-needs/<int:need_id>/', views.reader_needs_decide, name='reader_needs_decide'),
    # For readers: "Email me when it is added" and "He has answered this"
    path('socrates/company-request/watch/', views.company_request_watch, name='company_request_watch'),
    path('socrates/related/', views.socrates_related, name='socrates_related'),
    # The companies a short text in the box names (core/company_match.py)
    path('socrates/company-match/', views.socrates_company_match, name='socrates_company_match'),
    # Phrase of the Week (core/views/phrase_week.py): public, then the editor's
    path('phrase-of-the-week/', views.phrase_week_list, name='phrase_week_list'),
    path('phrase-of-the-week/<str:week>/', views.phrase_week_detail, name='phrase_week_detail'),
    path('phrase-of-the-week/<str:week>/rows/<str:figure>/', views.phrase_week_rows, name='phrase_week_rows'),
    path('admin/phrase-of-the-week/', views.phrase_week_admin, name='phrase_week_admin'),
    path('admin/phrase-of-the-week/draft/', views.phrase_week_admin_draft, name='phrase_week_admin_draft'),
    path('admin/phrase-of-the-week/<int:entry_id>/', views.phrase_week_admin_entry, name='phrase_week_admin_entry'),
    path('admin/phrase-of-the-week/<int:entry_id>/publish/', views.phrase_week_admin_publish, name='phrase_week_admin_publish'),
    path('admin/phrase-of-the-week/<int:entry_id>/withdraw/', views.phrase_week_admin_withdraw, name='phrase_week_admin_withdraw'),
    path('admin/phrase-of-the-week/<int:entry_id>/corrections/', views.phrase_week_admin_correction, name='phrase_week_admin_correction'),
    path('admin/phrase-of-the-week/<int:entry_id>/post-x/', views.phrase_week_admin_post_x, name='phrase_week_admin_post_x'),
    # The Release and the Record (core/views/release_record.py)
    path('news-releases/<int:release_id>/record/', views.release_record_member, name='release_record_member'),
    path('release-record/', views.release_record_list, name='release_record_list'),
    path('release-record/<int:release_id>/', views.release_record_public, name='release_record_public'),
    path('admin/release-record/', views.release_record_admin, name='release_record_admin'),
    path('admin/release-record/<int:release_id>/publish/', views.release_record_publish, name='release_record_publish'),
    path('admin/release-record/<int:release_id>/withdraw/', views.release_record_withdraw, name='release_record_withdraw'),
    path('admin/release-record/<int:release_id>/corrections/', views.release_record_correction, name='release_record_correction'),

    # News Scraping endpoints
    path('companies/<int:company_id>/scrape-news/', views.scrape_company_news, name='scrape_company_news'),
    path('companies/<int:company_id>/news-releases/', views.company_news_releases, name='company_news_releases'),
    path('companies/<int:company_id>/news-archive/', views.company_news_archive, name='company_news_archive'),
    path('tasks/<str:task_id>/status/', views.check_scrape_status, name='check_scrape_status'),

    # Platform stats (homepage)
    path('platform-stats/', views.platform_stats, name='platform_stats'),

    # Hero Section endpoints (homepage cards)
    path('hero-section/', views.hero_section_data, name='hero_section_data'),
    path('hero-section/set-featured/', views.set_featured_property, name='set_featured_property'),
    path('hero-section/reset-featured/', views.reset_featured_property, name='reset_featured_property'),

    # The Core Shack: the paid featured-company card (core/views/core_shack.py)
    path('core-shack/current/', views.core_shack_current, name='core_shack_current'),
    path('core-shack/archive/', views.core_shack_archive, name='core_shack_archive'),
    path('admin/core-shack/', views.admin_core_shack, name='admin_core_shack'),
    path('admin/core-shack/<int:feature_id>/', views.admin_core_shack_detail, name='admin_core_shack_detail'),
    path('admin/core-shack/<int:feature_id>/preview/', views.admin_core_shack_preview, name='admin_core_shack_preview'),
    path('admin/core-shack/<int:feature_id>/image/', views.admin_core_shack_image, name='admin_core_shack_image'),
    path('admin/core-shack/projects/<int:company_id>/', views.admin_core_shack_projects, name='admin_core_shack_projects'),
    path('admin/core-shack/plan/<int:company_id>/', views.admin_core_shack_plan, name='admin_core_shack_plan'),
    # The /advertise media kit: rate card and the monthly audience (core/views/advertising.py)
    path('advertise/', views.advertise_info, name='advertise_info'),
    path('admin/advertise/rates/', views.admin_advertise_rates, name='admin_advertise_rates'),
    # Service and dealer directory, superuser side (core/views/services_admin.py)
    path('admin/services/providers/', views.admin_service_providers, name='admin_service_providers'),
    path('admin/services/providers/<int:provider_id>/', views.admin_service_provider_detail,
         name='admin_service_provider_detail'),
    path('admin/services/providers/<int:provider_id>/extract/', views.admin_service_provider_extract,
         name='admin_service_provider_extract'),
    path('admin/services/onboard/', views.admin_service_onboard, name='admin_service_onboard'),
    path('admin/services/onboard/<int:run_id>/', views.admin_service_onboard_detail,
         name='admin_service_onboard_detail'),
    path('admin/services/mentions/', views.admin_service_mentions, name='admin_service_mentions'),
    path('admin/services/mentions/review/', views.admin_service_mention_review,
         name='admin_service_mention_review'),
    path('admin/services/categories/', views.admin_service_categories, name='admin_service_categories'),
    path('admin/services/review/', views.admin_service_review, name='admin_service_review'),
    path('admin/services/providers/<int:provider_id>/trust/', views.admin_service_provider_trust,
         name='admin_service_provider_trust'),
    path('admin/services/providers/<int:provider_id>/releases/', views.admin_service_provider_releases,
         name='admin_service_provider_releases'),
    path('admin/services/claims/', views.admin_service_claims, name='admin_service_claims'),
    path('admin/services/claims/<int:claim_id>/', views.admin_service_claim_decide, name='admin_service_claim_decide'),
    # The public directory (core/views/services.py, Phase 2)
    path('services/', views.services_directory, name='services_directory'),
    path('services/sitemap/', views.services_sitemap, name='services_sitemap'),
    path('services/claims/verify/', views.services_claim_verify, name='services_claim_verify'),
    path('services/<int:provider_id>/', views.services_provider_detail, name='services_provider_detail'),
    path('services/<int:provider_id>/claim/', views.services_claim, name='services_claim'),
    path('companies/<int:company_id>/service-providers/', views.company_service_providers,
         name='company_service_providers'),
    # Other companies' projects of the same metal in the same verified
    # province, for the project page (2026-12-09).
    path('projects/<int:project_id>/nearby/', company_extras_views.project_nearby, name='project_nearby'),
    path('projects/<int:project_id>/service-providers/', views.project_service_providers,
         name='project_service_providers'),
    path('financings/<int:financing_id>/dealers/', views.financing_dealers, name='financing_dealers'),
    # Figures for the flow-through guide (2026-12-09). Not under financings/:
    # the router's detail route would take it as a pk.
    path('financing-stats/flow-through/', views.flow_through_summary, name='flow_through_summary'),
    # Figures for the LIFE guide, the US-reader guide and the JORC guide
    # (2026-12-09): LIFE rounds on file, US symbols by market, ASX listings.
    path('financing-stats/life/', views.life_summary, name='life_summary'),
    path('listing-stats/us/', views.us_listing_summary, name='us_listing_summary'),
    path('listing-stats/asx/', views.asx_listing_companies, name='asx_listing_companies'),
    path('report-stats/technical-reports/', views.technical_reports_summary, name='technical_reports_summary'),
    path('commodity-stats/', views.commodity_summary, name='commodity_summary'),
    path('account/service-listings/', views.account_service_listings, name='account_service_listings'),
    path('account/service-listings/<int:provider_id>/', views.account_service_listing_detail,
         name='account_service_listing_detail'),

    # JMI market indexes (core/views/indexes.py)
    path('indexes/', views.indexes_list, name='indexes_list'),
    path('indexes/methodology/', views.index_methodology, name='index_methodology'),
    path('indexes/year/<int:year>/', views.index_year_review, name='index_year_review'),
    path('indexes/<slug:code>/history/', views.index_history, name='index_history'),
    path('indexes/<slug:code>/constituents/', views.index_constituents, name='index_constituents'),
    path('indexes/<slug:code>/events/', views.index_events, name='index_events'),
    path('indexes/<slug:code>/composition/', views.index_composition, name='index_composition'),
    path('indexes/<slug:code>/movers/', views.index_movers, name='index_movers'),
    path('indexes/<slug:code>/moved/', views.index_moved, name='index_moved'),
    # Every level as a CSV download, for the index page's Dataset markup (2026-12-09).
    path('indexes/<slug:code>/csv/', views.index_levels_csv, name='index_levels_csv'),
    path('companies/<int:company_id>/benchmark/', views.company_benchmark, name='company_benchmark'),
    path('companies/<int:company_id>/dilution-receipt/', views.company_dilution_receipt,
         name='company_dilution_receipt'),
    path('companies/<int:company_id>/drill-results/', views.company_drill_results,
         name='company_drill_results'),
    path('admin/indexes/review/', views.admin_index_review, name='admin_index_review'),

    # News Articles endpoints
    path('news/articles/', views.news_articles_list, name='news_articles_list'),
    path('news/releases/', views.news_release_feed, name='news_release_feed'),
    path('news-releases/<int:release_id>/assay/', views.release_assay, name='release_assay'),
    path('news/sources/', views.news_sources_list, name='news_sources_list'),
    path('news/sources/admin/', views.news_sources_admin, name='news_sources_admin'),
    path('news/sources/admin/<int:source_id>/', views.news_sources_admin, name='news_sources_admin_detail'),
    path('news/sources/admin/<int:source_id>/update/', views.news_source_update, name='news_source_update'),
    path('news/scrape/', views.news_scrape_trigger, name='news_scrape_trigger'),
    path('news/scrape/status/', views.news_scrape_status, name='news_scrape_status'),
    path('news/scrape/status/<int:job_id>/', views.news_scrape_status, name='news_scrape_status_detail'),


    # Investment Interest endpoints
    path('investment-interest/register/', views.register_investment_interest, name='register_investment_interest'),
    path('investment-interest/my-interest/<int:financing_id>/', views.get_my_investment_interest, name='get_my_investment_interest'),
    path('investment-interest/aggregate/<int:financing_id>/', views.get_financing_interest_aggregate, name='get_financing_interest_aggregate'),
    path('investment-interest/list/<int:financing_id>/', views.list_investment_interests, name='list_investment_interests'),
    path('investment-interest/<int:interest_id>/status/', views.update_investment_interest_status, name='update_investment_interest_status'),
    path('investment-interest/<int:interest_id>/withdraw/', views.withdraw_investment_interest, name='withdraw_investment_interest'),
    path('investment-interest/<int:interest_id>/update/', views.update_my_investment_interest, name='update_my_investment_interest'),
    path('investment-interest/export/<int:financing_id>/', views.export_investment_interests, name='export_investment_interests'),
    path('investment-interest/admin/dashboard/', views.admin_investment_interest_dashboard, name='admin_investment_interest_dashboard'),

    # Platform Subscription endpoints
    path('platform/tiers/', views.platform_subscription_tiers, name='platform_subscription_tiers'),
    path('platform/signup-offer/', views.platform_signup_offer, name='platform_signup_offer'),
    # Subscriber CSV exports (core/views/exports.py, docs/DATA_EXPORTS.md).
    # The company directory's old URL serves the company snapshot.
    path('companies/export/csv/', views.export_companies_csv, name='export_companies_csv'),
    path('exports/', views.export_catalog, name='export_catalog'),
    path('exports/history/', views.export_history, name='export_history'),
    path('exports/ping/', views.export_ping, name='export_ping'),
    path('exports/<slug:key>/csv/', views.export_download, name='export_download'),
    path('admin/exports/summary/', views.admin_exports_summary, name='admin_exports_summary'),
    path('admin/exports/logs/', views.admin_exports_logs, name='admin_exports_logs'),
    path('admin/exports/suspensions/', views.admin_export_suspend, name='admin_export_suspend'),
    path('admin/exports/suspensions/<int:user_id>/', views.admin_export_lift, name='admin_export_lift'),
    path('platform/subscription/', views.platform_subscription_status, name='platform_subscription_status'),
    path('platform/checkout/', views.platform_create_checkout, name='platform_create_checkout'),
    path('platform/checkout/confirm/', views.platform_confirm_checkout, name='platform_confirm_checkout'),
    path('platform/billing-portal/', views.platform_billing_portal, name='platform_billing_portal'),
    path('platform/webhooks/stripe/', views.platform_stripe_webhook, name='platform_stripe_webhook'),

    # Company plan — a mining company paying to edit its own page. Not a
    # platform tier; see core/company_access.py for who this actually unlocks.
    path('company/plan/', views.company_plan, name='company_plan'),
    path('company/subscription/', views.company_subscription_status, name='company_subscription_status'),
    path('company/checkout/', views.company_create_checkout, name='company_create_checkout'),
    path('company/checkout/confirm/', views.company_confirm_checkout, name='company_confirm_checkout'),
    path('company/billing-portal/', views.company_billing_portal, name='company_billing_portal'),
    path('company/webhooks/stripe/', views.company_stripe_webhook, name='company_stripe_webhook'),

    # Store endpoints
    path('store/ticker/', views.store_ticker, name='store_ticker'),
    path('store/checkout/', views.store_checkout, name='store_checkout'),
    path('store/webhook/', views.store_webhook, name='store_webhook'),

    # Company Scraping/Onboarding endpoints
    path('admin/companies/scrape-preview/', views.scrape_company_preview, name='scrape_company_preview'),
    path('admin/companies/scrape-save/', views.scrape_company_save, name='scrape_company_save'),
    path('admin/companies/scraping-jobs/', views.list_scraping_jobs, name='list_scraping_jobs'),
    path('admin/companies/scraping-jobs/<int:job_id>/', views.get_scraping_job, name='get_scraping_job'),
    path('admin/companies/<int:company_id>/backfill/', views.company_backfill, name='company_backfill'),
    path('admin/companies/failed-discoveries/', views.list_failed_discoveries, name='list_failed_discoveries'),
    path('admin/companies/failed-discoveries/<int:discovery_id>/retry/', views.retry_failed_discovery, name='retry_failed_discovery'),

    # Document Processing Summary (Superuser Dashboard)
    path('admin/document-summary/', views.document_processing_summary, name='document_processing_summary'),

    # Closed Financings (public page for displaying recently closed financings)
    path('closed-financings/', views.closed_financings_list, name='closed_financings_list'),
    path('closed-financings/create/', views.create_closed_financing, name='create_closed_financing'),
    path('closed-financings/<int:financing_id>/update/', views.update_closed_financing, name='update_closed_financing'),

    # Open Financings (public page; first 5 in full + locked stubs for free users)
    path('open-financings/', views.open_financings_list, name='open_financings_list'),

    # Weekly Industry Report (public archive)
    # Superuser: per-company Stockhouse Bullboard snippets for a week (posts nothing)
    path('admin/bullboard-snippets/', views.admin_bullboard_snippets, name='admin_bullboard_snippets'),
    # Superuser: the week's Reddit text post, for pasting by hand (posts nothing)
    path('admin/reddit-post/', views.admin_reddit_post, name='admin_reddit_post'),

    path('reports/weekly/', views.weekly_report_list, name='weekly_report_list'),
    path('reports/weekly/latest/', views.weekly_report_latest, name='weekly_report_latest'),
    path('reports/weekly/<str:week_ending>/', views.weekly_report_detail, name='weekly_report_detail'),
    path('reports/weekly/<str:week_ending>/data/', views.weekly_report_data, name='weekly_report_data'),
    path('reports/weekly/<str:week_ending>/pdf/', views.weekly_report_pdf, name='weekly_report_pdf'),

    # Weekly Financing Roundup (native SEO pages — JSON for the Next.js routes)
    path('reports/financings/', views.weekly_financings_list, name='weekly_financings_list'),
    # The monthly financing report; before the week pattern, which would
    # read "monthly" as a week.
    path('reports/financings/monthly/', views.monthly_financings_list, name='monthly_financings_list'),
    path('reports/financings/monthly/<str:month>/', views.monthly_financings_detail,
         name='monthly_financings_detail'),
    path('reports/financings/monthly/<str:month>/csv/', views.monthly_financings_csv,
         name='monthly_financings_csv'),
    path('reports/financings/<str:week_ending>/', views.weekly_financings_detail, name='weekly_financings_detail'),

    # ViewSet routes
    path('', include(router.urls)),
]
