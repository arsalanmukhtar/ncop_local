// sourcelayer-control.js - Direct Mapbox layer management using map-layers.js configuration

import { ncop_menu_items } from "./map-layers.js";
import LayerAttributePopup from "./layer-attribute-popup.js";
import {
  registerPMDWeatherIcons,
  registerEonetIcons,
  registerUsgsEarthquakeIcons,
} from "./map-icons.js";
import { ensureWndIcons } from "./wnd-hazards.js";

/**
 * SourceLayerControl Class
 *
 * Manages map layers directly using Mapbox addSource and addLayer functions.
 * Reads layer configuration from map-layers.js and applies it to the map.
 */
export class SourceLayerControl {
  constructor(map) {
    this.map = map;

    // Track active layers and their configuration
    this.activeLayers = new Map(); // key -> { sourceId, layerIds, config }

    // Track layer order (layers added later appear on top)
    this.layerOrder = [];

    // Flag to indicate if we're currently restoring layers
    this.isRestoringLayers = false;

    // Listen for style changes to restore layers
    this.setupStyleChangeHandler();

    // NEW: generic popup instance (binds itself when map is ready)
    this.layerAttributePopup = new LayerAttributePopup(this.map);
    // Optional global exposure for other modules/tools
    window.layerAttributePopup = this.layerAttributePopup;
    window.ncop_popup = this.layerAttributePopup;

    this._setupFeatureClickHandler();

    // NOTE: preloadAllSources() is intentionally NOT called on boot /
    // style.load. Mapbox's addSource for `type: "geojson"` eagerly fetches
    // the `data` URL, which was triggering dozens of Django API calls
    // (GDACS, EONET, USGS, WAQI, FFD...) on every refresh for layers the
    // user never toggled. Sources are now added lazily in addLayerByKey
    // only when the user actually activates a layer.
  }

  /**
   * ---------- Safety Helpers (non-invasive) ----------
   */
  _isStyleReady() {
    try {
      if (!this.map?.isStyleLoaded || !this.map?.getStyle) return false;
      const ready = this.map.isStyleLoaded();
      const style = this.map.getStyle();
      return !!(ready && style && Array.isArray(style.layers));
    } catch {
      return false;
    }
  }

  _safeQRF(point, options) {
    try {
      if (!this._isStyleReady()) return [];
      // If specific layer IDs are provided, ensure each exists before querying
      if (options?.layers && Array.isArray(options.layers)) {
        const validLayers = options.layers.filter((lid) =>
          this.map.getLayer(lid)
        );
        if (validLayers.length === 0) return [];
        return (
          this.map.queryRenderedFeatures(point, {
            ...options,
            layers: validLayers,
          }) || []
        );
      }
      return this.map.queryRenderedFeatures(point, options) || [];
    } catch {
      // Swallow transient Mapbox internal errors (e.g., featuresets undefined)
      return [];
    }
  }

  /**
   * Find layer configuration by key in the ncop_menu_items structure
   */
  findLayerConfig(layerKey) {
    for (const categoryKey in ncop_menu_items) {
      const category = ncop_menu_items[categoryKey];

      for (const subcategoryKey in category) {
        const subcategory = category[subcategoryKey];

        // Check in toggle items
        if (subcategory.toggle && subcategory.toggle[layerKey]) {
          return {
            config: subcategory.toggle[layerKey],
            categoryKey,
            subcategoryKey,
            itemType: "toggle",
          };
        }

        // Check in temporal items
        if (subcategory.temporal) {
          for (const temporalKey in subcategory.temporal) {
            if (temporalKey === layerKey) {
              return {
                config: subcategory.temporal[temporalKey],
                categoryKey,
                subcategoryKey,
                itemType: "temporal",
              };
            }
          }
        }

        // Check in button items
        if (subcategory.button && subcategory.button[layerKey]) {
          return {
            config: subcategory.button[layerKey],
            categoryKey,
            subcategoryKey,
            itemType: "button",
          };
        }

        // Check in dropdown items
        if (subcategory.dropdown && Array.isArray(subcategory.dropdown)) {
          for (const dropdownItem of subcategory.dropdown) {
            if (dropdownItem.options) {
              for (const optionKey in dropdownItem.options) {
                if (optionKey === layerKey) {
                  return {
                    config: dropdownItem.options[optionKey],
                    categoryKey,
                    subcategoryKey,
                    itemType: "dropdown",
                  };
                }
              }
            }
          }
        }

        // Check in static items
        if (subcategory.static && subcategory.static[layerKey]) {
          return {
            config: subcategory.static[layerKey],
            categoryKey,
            subcategoryKey,
            itemType: "static",
          };
        }

        // 🔥 NEW: Check in nested sections (like GDACS Alerts)
        const nestedSections = subcategory.nested || subcategory.subsections;
        if (nestedSections && typeof nestedSections === "object") {
          for (const nestedKey in nestedSections) {
            const nestedSection = nestedSections[nestedKey];

            // Check nested toggle items
            if (nestedSection.toggle && nestedSection.toggle[layerKey]) {
              return {
                config: nestedSection.toggle[layerKey],
                categoryKey,
                subcategoryKey,
                nestedKey,
                itemType: "toggle",
              };
            }

            // Check nested temporal items
            if (nestedSection.temporal && nestedSection.temporal[layerKey]) {
              return {
                config: nestedSection.temporal[layerKey],
                categoryKey,
                subcategoryKey,
                nestedKey,
                itemType: "temporal",
              };
            }

            // Check nested static items (where GDACS events are located)
            if (nestedSection.static && nestedSection.static[layerKey]) {
              return {
                config: nestedSection.static[layerKey],
                categoryKey,
                subcategoryKey,
                nestedKey,
                itemType: "static",
              };
            }

            // Check nested button items
            if (nestedSection.button && nestedSection.button[layerKey]) {
              return {
                config: nestedSection.button[layerKey],
                categoryKey,
                subcategoryKey,
                nestedKey,
                itemType: "button",
              };
            }
          }
        }
      }
    }

    return null;
  }

  /**
   * Preload all sources for all layers (optimized, only once per source)
   */
  preloadAllSources() {
    const sourcesSet = new Set();

    for (const categoryKey in ncop_menu_items) {
      const category = ncop_menu_items[categoryKey];

      for (const subcategoryKey in category) {
        const subcategory = category[subcategoryKey];

        // Handle direct items (toggle, temporal, button, dropdown, static)
        const items = [
          subcategory.toggle,
          subcategory.temporal,
          subcategory.button,
          subcategory.dropdown,
          subcategory.static,
        ].filter(Boolean);

        items.forEach((item) => {
          if (typeof item === "object") {
            for (const key in item) {
              const config = item[key];
              if (
                config &&
                config.source &&
                config.source.id &&
                !sourcesSet.has(config.source.id)
              ) {
                sourcesSet.add(config.source.id);
                this.addMapboxSource(config.source);
                console.debug(`🔧 Preloaded source: ${config.source.id}`);
              }
            }
          }
        });

        // 🔥 Handle nested subsections (GDACS, etc.)
        const nestedSections = subcategory.nested || subcategory.subsections;
        if (nestedSections && typeof nestedSections === "object") {
          for (const nestedKey in nestedSections) {
            const nestedSection = nestedSections[nestedKey];

            const nestedItems = [
              nestedSection.toggle,
              nestedSection.temporal,
              nestedSection.static,
              nestedSection.button,
            ].filter(Boolean);

            nestedItems.forEach((item) => {
              if (typeof item === "object") {
                for (const key in item) {
                  const config = item[key];
                  if (
                    config &&
                    config.source &&
                    config.source.id &&
                    !sourcesSet.has(config.source.id)
                  ) {
                    sourcesSet.add(config.source.id);
                    this.addMapboxSource(config.source);
                    console.debug(
                      `🔧 Preloaded nested source: ${config.source.id} (from ${nestedKey})`
                    );
                  }
                }
              }
            });
          }
        }
      }
    }

    console.debug(`✅ Preloaded ${sourcesSet.size} total sources`);
  }

  /**
   * Add a layer by its key from map-layers.js configuration
   * Only toggles layer visibility/loading, source is preloaded
   */
  async addLayerByKey(layerKey, shouldLog = true) {
    if (this.activeLayers.has(layerKey)) {
      if (shouldLog) console.warn(`⚠️ Layer "${layerKey}" is already active`);
      return false;
    }

    const layerInfo = this.findLayerConfig(layerKey);
    if (!layerInfo) {
      console.error(`❌ Layer configuration not found for key: "${layerKey}"`);
      return false;
    }

    const { config } = layerInfo;

    // Check if config has source and layers
    if (!config.source || !config.layers) {
      console.warn(
        `⚠️ Layer "${layerKey}" missing source or layers configuration`
      );
      return false;
    }

    try {
      // Lazily add the source if it isn't already on the map. Cheaper than
      // the old preload-everything-on-style.load approach.
      if (!this.map.getSource(config.source.id)) {
        this.addMapboxSource(config.source);
      }

      const layerIds = this.addMapboxLayers(config.layers, config.source.id);
      if (layerIds.length === 0) {
        return false;
      }

      // Store layer information
      this.activeLayers.set(layerKey, {
        sourceId: config.source.id,
        layerIds: layerIds,
        config: config,
      });

      // Track order
      this.layerOrder.push(layerKey);

      return true;
    } catch (error) {
      console.error(`❌ Error adding layer "${layerKey}":`, error);
      return false;
    }
  }

  /**
   * Remove a layer by its key (does NOT remove source)
   */
  removeLayerByKey(layerKey, shouldLog = true) {
    const layerInfo = this.activeLayers.get(layerKey);
    if (!layerInfo) {
      if (shouldLog)
        console.warn(`⚠️ Layer "${layerKey}" is not currently active`);
      return false;
    }

    try {
      // Remove layers only, keep source
      layerInfo.layerIds.reverse().forEach((layerId) => {
        if (this.map.getLayer(layerId)) {
          this.map.removeLayer(layerId);
        }
      });

      // Remove from tracking
      this.activeLayers.delete(layerKey);

      // Remove from order
      const orderIndex = this.layerOrder.indexOf(layerKey);
      if (orderIndex > -1) {
        this.layerOrder.splice(orderIndex, 1);
      }

      return true;
    } catch (error) {
      console.error(`❌ Error removing layer "${layerKey}":`, error);
      return false;
    }
  }

  /**
   * Add a Mapbox source from configuration
   */
  addMapboxSource(sourceConfig) {
    try {
      const { id, type, data, tiles, url, attribution, scheme, maxzoom, minzoom, tileSize, bounds,
        cluster, clusterRadius, clusterMaxZoom, clusterProperties } = sourceConfig;

      // Check if source already exists
      if (this.map.getSource(id)) {
        // console.log(`⚠️ Source ${id} already exists, skipping...`);
        return true;
      }

      const sourceDefinition = {
        type: type,
        ...(data && { data }), // For GeoJSON sources
        ...(tiles && { tiles }), // For vector/raster tile sources
        ...(!tiles && url && { url }), // TileJSON-described tile sources (e.g. OpenFreeMap roads)
        ...(attribution && { attribution }),
        ...(scheme && { scheme }), // For vector tile sources (e.g., 'tms')
        ...(maxzoom !== undefined && { maxzoom }),
        ...(minzoom !== undefined && { minzoom }),
        ...(tileSize && { tileSize }), // Now properly destructured
        ...(bounds && { bounds }), // tile sources: skip tiles outside the data extent
        // GeoJSON clustering (e.g. World Natural Disasters hazards)
        ...(cluster && { cluster: true }),
        ...(clusterRadius !== undefined && { clusterRadius }),
        ...(clusterMaxZoom !== undefined && { clusterMaxZoom }),
        ...(clusterProperties && { clusterProperties }),
      };

      // For raster sources, ensure we have proper defaults
      if (type === "raster") {
        // Set default tileSize if not provided
        if (!sourceDefinition.tileSize) {
          sourceDefinition.tileSize = 256; // Default tile size
        }

        // Add attribution if needed
        if (!sourceDefinition.attribution) {
          sourceDefinition.attribution = "";
        }
      }

      this.map.addSource(id, sourceDefinition);
      return true;
    } catch (error) {
      console.error("❌ Error adding source:", error);
      console.error("❌ Source config:", sourceConfig);
      return false;
    }
  }

  /**
   * Ensure custom icon images are loaded before adding symbol layers
   * Handles both local and remote images, and listens for styleimagemissing
   */
  ensureSymbolIconLoaded(iconName, iconPath, callback) {
    // If image is already loaded, callback immediately
    if (this.map.hasImage(iconName)) {
      callback();
      return;
    }
    // Try to load image
    this.map.loadImage(iconPath, (error, image) => {
      if (!error && image && !this.map.hasImage(iconName)) {
        this.map.addImage(iconName, image);
        callback();
      } else if (error) {
        console.error(`❌ Error loading icon image '${iconPath}':`, error);
      }
    });
    // Listen for styleimagemissing to reload if style changes
    this.map.on("styleimagemissing", (e) => {
      if (e.id === iconName && !this.map.hasImage(iconName)) {
        this.map.loadImage(iconPath, (error, image) => {
          if (!error && image) {
            this.map.addImage(iconName, image);
            callback();
          }
        });
      }
    });
  }

  /**
   * Add Mapbox layers from configuration (in order)
   */
  /**
   * Add Mapbox layers from configuration (in order) with GDACS icon support
   */
  addMapboxLayers(layersConfig, sourceId) {
    const addedLayers = [];
    try {
      layersConfig.forEach((layerConfig) => {
        const layerId = layerConfig.id;
        const isPMDWeatherLayer =
          sourceId === "pmd_weather_stations-source" ||
          layerId === "pmd_weather_stations-sun-symbol" ||
          layerId === "pmd_weather_stations-rain-symbol";
        const isEonetLayer =
          typeof sourceId === "string" && sourceId.startsWith("eonet_");
        const isUsgsEarthquakeLayer =
          typeof sourceId === "string" && sourceId.startsWith("usgs_");
        // World Natural Disasters markers are canvas images: register them before the layer draws
        if (typeof sourceId === "string" && sourceId.startsWith("wnd_")) ensureWndIcons(this.map);

        if (this.map.getLayer(layerId)) {
          addedLayers.push(layerId);
          return;
        }

        const layer = {
          id: layerId,
          type: layerConfig.type,
          source: sourceId,
          ...(layerConfig["source-layer"] && {
            "source-layer": layerConfig["source-layer"],
          }),
          ...(layerConfig.paint && { paint: layerConfig.paint }),
          ...(layerConfig.layout && { layout: layerConfig.layout }),
          ...(layerConfig.filter && { filter: layerConfig.filter }),
          ...(layerConfig.minzoom !== undefined && { minzoom: layerConfig.minzoom }),
          ...(layerConfig.maxzoom !== undefined && { maxzoom: layerConfig.maxzoom }),
        };

        // Handle symbol layers with icon-image
        if (
          layer.type === "symbol" &&
          layer.layout &&
          layer.layout["icon-image"]
        ) {
          if (isUsgsEarthquakeLayer) {
            registerUsgsEarthquakeIcons(this.map);
            this._addLayerAtCorrectOrder(layer);
            addedLayers.push(layerId);
            return;
          }

          if (isEonetLayer) {
            registerEonetIcons(this.map);
            this._addLayerAtCorrectOrder(layer);
            addedLayers.push(layerId);
            return;
          }

          if (isPMDWeatherLayer) {
            registerPMDWeatherIcons(this.map);
            this._addLayerAtCorrectOrder(layer);
            addedLayers.push(layerId);
            return;
          }

          const iconImage = layer.layout["icon-image"];

          // Check if this is a GDACS layer with conditional expressions or direct icon URL usage
          const isGDACSLayer = sourceId && sourceId.startsWith("gdacs_");
          const isComplexExpression =
            Array.isArray(iconImage) && iconImage[0] === "case";
          const isDirectIconExpression =
            Array.isArray(iconImage) &&
            iconImage.length === 3 &&
            iconImage[0] === "case" &&
            Array.isArray(iconImage[1]) &&
            iconImage[1][0] === "has" &&
            iconImage[1][1] === "icon";

          if (isGDACSLayer && (isComplexExpression || isDirectIconExpression)) {
            console.debug(
              `Setting up GDACS layer with dynamic icons: ${layerId}`
            );
            layer.layout["icon-image"] = [
              "case",
              ["has", "icon"],
              ["get", "icon"],
              "red-dot",
            ];
            layer.layout["icon-size"] = layer.layout["icon-size"] || 0.6;
            this._addLayerAtCorrectOrder(layer);
            addedLayers.push(layerId);
            this.setupGDACSIconHandling(sourceId, layerId);
          } else if (typeof iconImage === "string") {
            let iconPath = iconImage;
            if (
              !iconImage.includes("/") &&
              !iconImage.endsWith(".webp") &&
              !iconImage.endsWith(".png") &&
              !iconImage.startsWith("http")
            ) {
              iconPath = `/static/icons/map_icons/layer_icons/${iconImage}.webp`;
            }

            this.ensureSymbolIconLoaded(iconImage, iconPath, () => {
              const tryAddLayer = () => {
                if (this.map.getSource(sourceId)) {
                  this._addLayerAtCorrectOrder(layer);
                  addedLayers.push(layerId);
                } else {
                  setTimeout(tryAddLayer, 100);
                }
              };
              tryAddLayer();
            });
          } else {
            this._addLayerAtCorrectOrder(layer);
            addedLayers.push(layerId);
          }
        } else {
          // Non-symbol layers and symbol layers without icons.
          this._addLayerAtCorrectOrder(layer);
          addedLayers.push(layerId);
        }
      });

      // After adding, move all label layers to the top to ensure they stay above all others
      this.ensureLabelsOnTop();

      return addedLayers;
    } catch (error) {
      console.error("❌ Error adding layers:", error);
      return addedLayers;
    }
  }

  /**
   * Set up dynamic icon handling for GDACS layers
   */
  setupGDACSIconHandling(sourceId, layerId) {
    if (!sourceId || !sourceId.startsWith("gdacs_")) {
      return;
    }

    console.debug(`Setting up GDACS icon handling for source: ${sourceId}`);

    // Listen for data changes on this source
    const handleSourceData = (e) => {
      if (e.sourceId === sourceId && e.isSourceLoaded) {
        this.updateGDACSIcons(sourceId, layerId);
        // Remove listener after first successful load
        this.map.off("sourcedata", handleSourceData);
      }
    };

    this.map.on("sourcedata", handleSourceData);

    // Also try to update immediately if data is already loaded
    setTimeout(() => {
      this.updateGDACSIcons(sourceId, layerId);
    }, 1000);
  }

  /**
   * Update GDACS icons using the icon URLs from the API response
   */
  updateGDACSIcons(sourceId, layerId) {
    try {
      const source = this.map.getSource(sourceId);
      if (!source) return;

      // Get the GeoJSON data
      const data = source._data;
      if (!data || !data.features) return;

      // Collect unique icon URLs from features
      const iconUrls = new Set();
      data.features.forEach((feature) => {
        if (feature.properties && feature.properties.icon) {
          iconUrls.add(feature.properties.icon);
        }
      });

      if (iconUrls.size === 0) return;

      console.debug(
        `Found ${iconUrls.size} unique GDACS icons to preload for ${sourceId}`
      );

      // Preload all unique icon URLs
      this.preloadGDACSIconsFromUrls(iconUrls)
        .then(() => {
          console.debug(`✅ Preloaded all GDACS icons for ${sourceId}`);
        })
        .catch((error) => {
          console.error("Error preloading GDACS icons:", error);
        });
    } catch (error) {
      console.error("Error updating GDACS icons:", error);
    }
  }

  /**
   * Preload GDACS icons from URLs
   */
  async preloadGDACSIconsFromUrls(iconUrls) {
    try {
      // Load all icons in parallel
      const loadPromises = Array.from(iconUrls).map((iconUrl) =>
        this.loadRemoteIcon(iconUrl)
      );
      await Promise.all(loadPromises);
    } catch (error) {
      console.error("Error preloading GDACS icons from URLs:", error);
    }
  }

  /**
   * Load remote icon and add to map
   */
  async loadRemoteIcon(iconUrl) {
    try {
      // Use the URL itself as the icon name
      if (this.map.hasImage(iconUrl)) {
        console.debug(`Icon already loaded: ${iconUrl}`);
        return;
      }

      console.debug(`Loading GDACS icon: ${iconUrl}`);

      const response = await fetch(iconUrl);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);

      const blob = await response.blob();
      const img = await createImageBitmap(blob);

      // Add the image using the URL as the key
      this.map.addImage(iconUrl, img);
      console.debug(`✅ Loaded remote icon: ${iconUrl}`);
    } catch (error) {
      console.error(`❌ Error loading remote icon ${iconUrl}:`, error);

      // Ensure fallback icon exists
      if (!this.map.hasImage("red-dot")) {
        this.ensureSymbolIconLoaded(
          "red-dot",
          "/static/icons/map_icons/layer_icons/red-dot.webp",
          () => {
            console.debug("Fallback red-dot icon loaded");
          }
        );
      }
    }
  }

  /**
   * Move all label layers to the top of the stack
   */
  ensureLabelsOnTop() {
    try {
      const style = this.map.getStyle();
      if (!style || !style.layers) return;
      // Find all label layers (symbol layers with text-field)
      const labelLayers = style.layers.filter(
        (layer) =>
          layer.type === "symbol" && layer.layout && layer.layout["text-field"]
      );
      // Move each label layer to the top, preserving their relative order
      labelLayers.forEach((labelLayer) => {
        if (this.map.getLayer(labelLayer.id)) {
          this.map.moveLayer(labelLayer.id);
        }
      });
    } catch (error) {
      console.error("❌ Error ensuring labels on top:", error);
    }
  }

  /**
   * Remove Mapbox layers and source
   */
  removeMapboxLayersAndSource(sourceId, layerIds) {
    try {
      // Remove layers first (reverse order)
      layerIds.reverse().forEach((layerId) => {
        if (this.map.getLayer(layerId)) {
          this.map.removeLayer(layerId);
        }
      });

      // Remove source
      this.removeMapboxSource(sourceId);
    } catch (error) {
      console.error("❌ Error removing layers/source:", error);
    }
  }

  /**
   * Remove Mapbox source
   */
  removeMapboxSource(sourceId) {
    try {
      if (this.map.getSource(sourceId)) {
        this.map.removeSource(sourceId);
      }
    } catch (error) {
      console.error("❌ Error removing source:", error);
    }
  }

  /**
   * Toggle layer visibility
   */
  toggleLayerByKey(layerKey) {
    if (this.activeLayers.has(layerKey)) {
      return this.removeLayerByKey(layerKey);
    } else {
      return this.addLayerByKey(layerKey);
    }
  }

  /**
   * Check if layer is active
   */
  isLayerActive(layerKey) {
    return this.activeLayers.has(layerKey);
  }

  /**
   * Get all active layer keys
   */
  getActiveLayerKeys() {
    return Array.from(this.activeLayers.keys());
  }

  /**
   * Compute the correct `beforeId` for stacking a new layer so the global
   * z-order is always:
   *     top:    labels (symbol + text-field)   — stay on top
   *             NCOP vector layers              (fill / line / circle / symbol)
   *             NCOP raster layers              (raster / raster-dem)
   *     bottom: basemap
   * Returns undefined when the layer should go at the top of the style
   * (e.g. the style has no label layer yet).
   *
   * Rule: vectors insert just below the first label. Rasters insert just
   * below the first NCOP vector (so vectors always cover rasters); if no
   * NCOP vector is on the map yet, the raster goes just below the label.
   *
   * Manual user re-ordering via the Layer Order panel bypasses this because
   * applyLayerOrder() calls map.addLayer() without a beforeId.
   */
  computeBeforeId(layerType, opts = {}) {
    const style = this.map.getStyle?.();
    if (!style || !Array.isArray(style.layers)) return undefined;

    let firstLabel;
    for (const l of style.layers) {
      if (l.type === "symbol" && l.layout?.["text-field"]) {
        firstLabel = l.id;
        break;
      }
    }

    // ---- Temporal branch -----------------------------------------------
    // Strict NCOP z-order rule: temporal layers (raster OR vector) must
    // always sit BELOW every NCOP normal vector layer so click-popups go
    // to the user-toggled vectors first.  We walk style layers in z-order
    // (bottom → top) and return the FIRST NCOP-owned layer that is NOT in
    // the temporal registry — that becomes our beforeId, slotting the new
    // temporal directly below it.  If no normal NCOP layers exist, fall
    // back to firstLabel so the temporal still sits beneath labels.
    if (opts.isTemporal === true) {
      const tempReg =
        window.__ncop_temporal_registry instanceof Set
          ? window.__ncop_temporal_registry
          : null;
      const ownIds = this._collectOurAllLayerIds();
      for (const l of style.layers) {
        if (!ownIds.has(l.id)) continue;
        if (tempReg && tempReg.has(l.id)) continue; // skip other temporals
        return l.id;
      }
      return firstLabel;
    }

    // ---- Non-temporal branches (existing behavior) ---------------------
    const isRaster = layerType === "raster" || layerType === "raster-dem";
    if (!isRaster) return firstLabel; // vector → below labels

    // Raster → below the first NCOP vector (if any), else below labels.
    const ourVectorIds = this._collectOurVectorLayerIds(style.layers);
    for (const l of style.layers) {
      if (ourVectorIds.has(l.id)) return l.id;
    }
    return firstLabel;
  }

  // Like _collectOurVectorLayerIds but returns ALL NCOP-owned layer IDs
  // (any type — vector, raster, symbol).  Used by the temporal branch of
  // computeBeforeId() which needs to find the first non-temporal NCOP
  // layer regardless of type, so a new temporal lands directly under it.
  _collectOurAllLayerIds() {
    const ownIds = new Set();
    for (const [, info] of this.activeLayers) {
      info?.layerIds?.forEach((id) => ownIds.add(id));
    }
    if (window.__ncop_layer_registry instanceof Set) {
      for (const id of window.__ncop_layer_registry) ownIds.add(id);
    }
    return ownIds;
  }

  _collectOurVectorLayerIds(styleLayers) {
    const vectorTypes = new Set(["fill", "line", "circle", "symbol"]);
    const ownIds = new Set();

    // Our static layers
    for (const [, info] of this.activeLayers) {
      info?.layerIds?.forEach((id) => ownIds.add(id));
    }
    // Module-level registry other NCOP modules (temporal, RainViewer)
    // populate when they add layers.
    if (window.__ncop_layer_registry instanceof Set) {
      for (const id of window.__ncop_layer_registry) ownIds.add(id);
    }

    const result = new Set();
    for (const l of styleLayers) {
      if (ownIds.has(l.id) && vectorTypes.has(l.type)) result.add(l.id);
    }
    return result;
  }

  /**
   * Add a configured layer at the correct z-order position, deferring to
   * computeBeforeId(). Centralizes all the "labelLayerId ? .. : .." branches
   * that used to live throughout addMapboxLayers.
   */
  _addLayerAtCorrectOrder(layer) {
    const beforeId = this.computeBeforeId(layer.type);
    if (beforeId) this.map.addLayer(layer, beforeId);
    else this.map.addLayer(layer);
  }

  /**
   * Get layer information
   */
  getLayerInfo(layerKey) {
    return this.activeLayers.get(layerKey);
  }

  /**
   * Remove all active layers
   */
  removeAllLayers() {
    const layerKeys = Array.from(this.activeLayers.keys());
    layerKeys.forEach((layerKey) => {
      this.removeLayerByKey(layerKey, false);
    });
  }

  /**
   * Get layer count
   */
  getLayerCount() {
    return this.activeLayers.size;
  }

  /**
   * Setup style change handler to restore layers after basemap changes.
   * Only listen on `style.load` — `styledata` was a backup that fires several
   * times during style loading and caused duplicate restores (2x layer adds
   * on every basemap switch).
   */
  setupStyleChangeHandler() {
    this.map.on("style.load", () => {
      this.handleStyleLoad();
    });
  }

  /**
   * Handle style load event - restore all active layers
   */
  handleStyleLoad() {
    // Prevent multiple restoration attempts
    if (this.isRestoringLayers) {
      return;
    }

    // Only restore if we have active layers
    if (this.activeLayers.size === 0) {
      return;
    }

    this.isRestoringLayers = true;

    // Save order, clear tracking (setStyle already wiped the map's layers),
    // then re-add immediately. `style.load` fires when the style is ready
    // to accept sources and layers — the previous code's 300ms + 100ms*N
    // delays were a superstitious safety net that sometimes let a layer
    // slip through (user had to re-toggle it). Microtask boundary via
    // Promise.resolve() gives the map one tick to finish any synchronous
    // post-style-load housekeeping.
    const orderToRestore = [...this.layerOrder];
    this.activeLayers.clear();
    this.layerOrder = [];

    Promise.resolve().then(() => {
      for (const layerKey of orderToRestore) {
        try {
          this.addLayerByKey(layerKey, false);
        } catch (e) {
          console.warn(`Failed to restore layer '${layerKey}':`, e);
        }
      }
      this.isRestoringLayers = false;
    });
  }

  /**
   * Manually trigger layer restoration (for external use)
   */
  restoreAllLayers() {
    this.handleStyleLoad();
  }

  /**
   * Get active layers info for debugging
   */
  getActiveLayersInfo() {
    const info = {
      count: this.activeLayers.size,
      layers: Array.from(this.activeLayers.entries()).map(([key, data]) => ({
        key,
        sourceId: data.sourceId,
        layerIds: data.layerIds,
        config: data.config,
      })),
      order: [...this.layerOrder],
      isRestoring: this.isRestoringLayers,
    };
    return info;
  }

  /**
   * Get configs for all vector tile layers (for popup)
   */
  getVectorTileLayerConfigs() {
    const configs = {};
    for (const categoryKey in ncop_menu_items) {
      const category = ncop_menu_items[categoryKey];
      for (const subcategoryKey in category) {
        const subcategory = category[subcategoryKey]; // FIXED: was subcategory=subcategory[subcategoryKey]
        if (subcategory.toggle) {
          for (const layerKey in subcategory.toggle) {
            const config = subcategory.toggle[layerKey];
            if (config.source && config.source.type === "vector") {
              configs[layerKey] = config;
            }
          }
        }
      }
    }
    return configs;
  }

  /**
   * Get configs for all DEW polygons (for popup)
   */
  getDewPolygonConfigs() {
    // This should return configs for all DEW polygons currently on the map
    // For now, we use a simple structure: { dew_exposure_{id}: { label, ... } }
    const configs = {};
    if (window.exposureLayersMap) {
      window.exposureLayersMap.forEach((info, exposureId) => {
        configs[`dew_exposure_${exposureId}`] = {
          label: `DEW Exposure #${exposureId}`,
          // Add more config options here if needed
        };
      });
    }
    return configs;
  }

  /**
   * Setup map click handler for vector tile feature popup
   */
  _setupFeatureClickHandler() {
    // ✅ FIXED: Removed duplicate click handler that was blocking the popup
    // The LayerAttributePopup now handles all clicks properly

    // Only keep mousemove for cursor changes (no click handler needed here)
    this.map.on("mousemove", (e) => {
      if (!this._isStyleReady()) {
        this.map.getCanvas().style.cursor = "";
        return;
      }
      let pointer = false;
      for (const layerKey of this.getActiveLayerKeys()) {
        const info = this.getLayerInfo(layerKey);
        const config = info?.config;
        if (config?.source?.type === "vector") {
          const layerId = info.layerIds?.[0];
          if (!layerId || !this.map.getLayer(layerId)) continue;
          const features = this._safeQRF(e.point, { layers: [layerId] });
          if (features && features.length > 0) {
            pointer = true;
            break;
          }
        }
      }
      this.map.getCanvas().style.cursor = pointer ? "pointer" : "";
    });

    // ✅ Click handling is now done by LayerAttributePopup - removed duplicate handler
  }

  /**
   * Position popup at top right of viewport
   */
  _positionPopupTopRight() {
    // const el = this.layerAttributePopup.popupEl;
    el.style.position = "fixed";
    el.style.top = "24px";
    el.style.right = "32px";
    el.style.zIndex = "9999";
    el.style.maxWidth = "340px";
  }
}
