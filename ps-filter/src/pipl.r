#include "PIDefines.h"
#ifdef __PIMac__
  #include "PIGeneral.r"
  #include "PIUtilities.r"
#elif defined(__PIWin__)
  #define Rez
  #include "PIGeneral.h"
  #include "PIUtilities.r"
#endif
#include "PITerminology.h"
#include "PIActions.h"

#define vendorName "AffinityPlugin"
#define plugInName "AffinityBridge"
#define plugInAction "Invert RGB test filter"
#define plugInSuiteID 'afpx'
#define plugInClassID plugInSuiteID
#define plugInEventID plugInClassID
#define plugInUniqueID "b2f8d3a1-6f37-4e7f-9c5a-0e1d2c3b4a59"
#define RESOURCE_ID 16001

/* Gate B1 第二条目：同 DLL 里的第二个 PiPL 资源 = 第二个菜单项（验「一条 .8bf 能出多条」） */
#define plugInName2 "AffinityBridge2"
#define plugInUniqueID2 "c3e9a4b2-7a48-4f80-8d6b-1f2e3d4c5b6a"
#define RESOURCE_ID2 16002

resource 'PiPL' ( RESOURCE_ID, "AffinityBridge", purgeable )
{
  {
    Kind { Filter },
    Name { plugInName },
    Category { vendorName },
    Version { (latestFilterVersion << 16) | latestFilterSubVersion },
    Component { ComponentNumber, plugInName },
    #ifdef __PIMac__
      CodeMacIntel64 { "PluginMain" },
    #else
      #if defined(_WIN64)
        CodeWin64X86 { "PluginMain" },
      #else
        CodeWin32X86 { "PluginMain" },
      #endif
    #endif
    HasTerminology { plugInClassID, plugInEventID, RESOURCE_ID, plugInUniqueID },
    SupportedModes
    {
      noBitmap, doesSupportGrayScale,
      noIndexedColor, doesSupportRGBColor,
      noCMYKColor, noHSLColor, noHSBColor, noMultichannel,
      noDuotone, noLABColor
    },
    EnableInfo { "in (PSHOP_ImageMode, RGBMode, GrayScaleMode)" },
    PlugInMaxSize { 2000000, 2000000 },
    FilterLayerSupport { doesSupportFilterLayers },
    FilterCaseInfo
    {
      {
        inWhiteMat, outWhiteMat, doNotWriteOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, doNotWriteOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, doNotWriteOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination
      }
    }
  }
};

resource 'PiPL' ( RESOURCE_ID2, "AffinityBridge2", purgeable )
{
  {
    Kind { Filter },
    Name { plugInName2 },
    Category { vendorName },
    Version { (latestFilterVersion << 16) | latestFilterSubVersion },
    Component { ComponentNumber, plugInName2 },
    #ifdef __PIMac__
      CodeMacIntel64 { "PluginMain2" },
    #else
      #if defined(_WIN64)
        CodeWin64X86 { "PluginMain2" },
      #else
        CodeWin32X86 { "PluginMain2" },
      #endif
    #endif
    HasTerminology { plugInClassID, plugInEventID, RESOURCE_ID2, plugInUniqueID2 },
    SupportedModes
    {
      noBitmap, doesSupportGrayScale,
      noIndexedColor, doesSupportRGBColor,
      noCMYKColor, noHSLColor, noHSBColor, noMultichannel,
      noDuotone, noLABColor
    },
    EnableInfo { "in (PSHOP_ImageMode, RGBMode, GrayScaleMode)" },
    PlugInMaxSize { 2000000, 2000000 },
    FilterLayerSupport { doesSupportFilterLayers },
    FilterCaseInfo
    {
      {
        inWhiteMat, outWhiteMat, doNotWriteOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, doNotWriteOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, doNotWriteOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination,
        inWhiteMat, outWhiteMat, writeOutsideSelection, filtersLayerMasks, worksWithBlankData, copySourceToDestination
      }
    }
  }
};
