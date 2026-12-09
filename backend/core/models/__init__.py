"""
Core models package.

All models are re-exported here so that `from core.models import ModelName`
continues to work everywhere.
"""

from .users import (  # noqa: F401
    User,
    Company,
)
from .mining import (  # noqa: F401
    Project,
    ResourceEstimate,
    EconomicStudy,
    Financing,
    FinancingStructure,
    FinancingAmendment,
)
from .market import (  # noqa: F401
    MarketData,
    CommodityPrice,
    MetalPrice,
    StockPrice,
)
from .indexes import (  # noqa: F401
    IndexDefinition,
    IndexConstituent,
    IndexValue,
    IndexEvent,
    IndexYearReview,
    ShareConsolidation,
    ShareCountSnapshot,
)
from .news import (  # noqa: F401
    NewsRelease,
    NewsSummaryBatch,
    Document,
    DocumentChunk,
    NewsChunk,
    DocumentProcessingJob,
    NewsSource,
    NewsArticle,
    NewsScrapeJob,
    NewsReleaseFlag,
    NewsReportFlag,
    DismissedNewsURL,
    CompanyPerson,
    CompanyDocument,
    ScrapingJob,
    FailedCompanyDiscovery,
    CompanyVerificationLog,
    FailedTaskLog,
    NewsCrawlCheck,
    HeldNewsItem,
    ReleaseDateFlag,
)
from .financials import (  # noqa: F401
    FINANCIAL_JOB_TYPES,
    MAX_JOB_URL_LENGTH,
    FinancialDocument,
    FinancialHuntState,
    FinancialDocumentSection,
    FinancialPipelineRun,
)
from .circulars import (  # noqa: F401
    CIRCULAR_JOB_TYPE,
    CIRCULAR_DOCUMENT_TYPE,
    InformationCircular,
    CircularHuntState,
    CircularSection,
    CircularPipelineRun,
)
from .insiders import (  # noqa: F401
    InsiderFiling,
    InsiderCoverageState,
    InsiderFetchRun,
)
from .management import ManagementScrapeState  # noqa: F401
from .community import (  # noqa: F401
    Watchlist,
    ForumDiscussion,
    ForumMessage,
    UserPresence,
    ForumMembership,
    SpeakerEvent,
    EventSpeaker,
    EventRegistration,
    EventQuestion,
    EventQuestionUpvote,
    EventReaction,
    GlossaryTerm,
    GlossaryTermSubmission,
    Guide,
    UserAIUsage,
    PlatformSubscription,
    PlatformSubscriptionInvoice,
    ProcessedStripeEvent,
    EditorQuestionThread,
    EditorQuestionMessage,
)
from .socrates import (  # noqa: F401
    SocratesDialogue,
    SocratesTurn,
    SocratesSpend,
    SocratesCostSettings,
    SocratesReminder,
)
from .reader_questions import (  # noqa: F401
    CompanyRequest,
    CompanyRequestSpelling,
    CompanyLookupMiss,
    CompanyRequestWatcher,
    ReaderNeed,
    ReaderCase,
    ReaderProposal,
    ReaderNeedsRun,
)
from .core_shack import (  # noqa: F401
    CoreShackFeature,
)
from .phrase_week import PhraseCorrection, PhraseOfTheWeek  # noqa: F401
from .release_record import ReleaseRecord, ReleaseRecordCorrection  # noqa: F401
from .advertising import AdvertisingRates, AudienceSnapshot  # noqa: F401
from .services import (  # noqa: F401
    ServiceCategory,
    ServiceClaimRequest,
    ServiceProviderMember,
    ServiceProvider,
    ServiceProviderAlias,
    ServiceOffering,
    ServiceOffice,
    ServiceCertification,
    ServiceMention,
    ServiceOnboardingRun,
    ServiceProviderRelease,
)
from .properties import (  # noqa: F401
    ProspectorProfile,
    ProspectorCommissionAgreement,
    PropertyListing,
    PropertyMedia,
    PropertyInquiry,
    InquiryMessage,
    PropertyWatchlist,
    FeaturedPropertyConfig,
    CompanyResource,
    SpeakingEvent,
    CompanySubscription,
    SubscriptionInvoice,
    CompanyAccessRequest,
)
from .financial_hub import (  # noqa: F401
    EducationalModule,
    ModuleCompletion,
    AccreditedInvestorQualification,
    SubscriptionAgreement,
    InvestmentTransaction,
    FinancingAggregate,
    PaymentInstruction,
    DRSDocument,
    InvestmentInterest,
    InvestmentInterestAggregate,
)
from .reports import (  # noqa: F401
    WeeklyIndustryReport,
    MonthlyFinancingReport,
    XPost,
)
from .exports import (  # noqa: F401
    ExportLog,
    ExportSuspension,
)
from .store import (  # noqa: F401
    StoreCategory,
    StoreProduct,
    StoreProductImage,
    StoreProductVariant,
    StoreDigitalAsset,
    StoreCart,
    StoreCartItem,
    StoreOrder,
    StoreOrderItem,
    StoreShippingRate,
    StoreProductShare,
    StoreRecentPurchase,
    StoreProductInquiry,
    UserStoreBadge,
)
