package com.bookmap.orderflow.round;

import java.awt.Color;
import java.awt.Font;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

import com.bookmap.orderflow.core.InstrumentClassifier;
import com.bookmap.orderflow.core.PriceTicks;

import velox.api.layer1.annotations.Layer1ApiVersion;
import velox.api.layer1.annotations.Layer1ApiVersionValue;
import velox.api.layer1.annotations.Layer1SimpleAttachable;
import velox.api.layer1.annotations.Layer1StrategyName;
import velox.api.layer1.common.Log;
import velox.api.layer1.data.InstrumentInfo;
import velox.api.layer1.data.TradeInfo;
import velox.api.layer1.messages.indicators.Layer1ApiUserMessageModifyIndicator.GraphType;
import velox.api.layer1.simplified.Api;
import velox.api.layer1.simplified.CustomModule;
import velox.api.layer1.simplified.DepthDataListener;
import velox.api.layer1.simplified.Indicator;
import velox.api.layer1.simplified.InitialState;
import velox.api.layer1.simplified.IntervalListener;
import velox.api.layer1.simplified.Intervals;
import velox.api.layer1.simplified.Parameter;
import velox.api.layer1.simplified.TimeListener;
import velox.api.layer1.simplified.TradeDataListener;

/**
 * Display-only round psychological levels (e.g. NQ 26000/26100, ES 6800/6820).
 *
 * <p>Defaults: NQ every <b>100</b> pts, ES every <b>20</b> pts. Set
 * {@code Level step pts (0=auto)} to override (e.g. ES 10, NQ 50).
 * {@code Levels above/below} control how many grid lines are drawn around mid.
 *
 * <p>Lanes are bound to absolute prices so crossing a level does not drag a
 * series vertically across the chart.
 */
@Layer1SimpleAttachable
@Layer1StrategyName("Round Levels")
@Layer1ApiVersion(Layer1ApiVersionValue.VERSION2)
public class RoundLevelsModule implements
        CustomModule,
        TradeDataListener,
        DepthDataListener,
        TimeListener,
        IntervalListener {

    /** Max levels each side of mid (Bookmap forbids late registerIndicator). */
    private static final int MAX_EACH_SIDE = 20;
    /** Total lanes = above + below. */
    private static final int MAX_LEVELS = MAX_EACH_SIDE * 2;

    private static final double AUTO_STEP_NQ = 100.0;
    private static final double AUTO_STEP_ES = 20.0;
    private static final double AUTO_STEP_OTHER = 100.0;

    /** Soft steel — stays behind LVN/HVN / trade markers. */
    private static final Color COL_LEVEL = new Color(160, 170, 190);

    private static final java.util.concurrent.ConcurrentHashMap<String, BufferedImage> ICON_CACHE =
            new java.util.concurrent.ConcurrentHashMap<>();

    @Parameter(name = "Level step pts (0=auto)", step = 1.0)
    Double levelStepPts = 0.0;

    @Parameter(name = "Levels above", step = 1.0)
    Double levelsAbove = 10.0;

    @Parameter(name = "Levels below", step = 1.0)
    Double levelsBelow = 10.0;

    @Parameter(name = "Show price labels")
    Boolean showLabels = true;

    @Parameter(name = "Line width", step = 1.0)
    Double lineWidth = 1.0;

    private double pips = 0.25;
    private String alias = "";
    private String instrumentRole = "OTHER";
    private long nowNs;
    private int bestBidTick = Integer.MIN_VALUE;
    private int bestAskTick = Integer.MIN_VALUE;
    private double lastMidPts = Double.NaN;

    private final Indicator[] lines = new Indicator[MAX_LEVELS];
    private final LevelSlot[] slots = new LevelSlot[MAX_LEVELS];
    private int appliedWidth = -1;

    /**
     * One Bookmap indicator lane bound to a fixed chart price until that price
     * leaves the display set. On a price change for the same lane, emit NaN for
     * one interval before the new value so Bookmap does not draw a vertical.
     */
    private static final class LevelSlot {
        double boundPts = Double.NaN;
        double plottedPts = Double.NaN;
        double iconPts = Double.NaN;
        boolean breaking;
    }

    @Override
    public void initialize(String alias, InstrumentInfo info, Api api, InitialState initialState) {
        this.alias = alias;
        pips = info.pips > 0 ? info.pips : 0.25;
        instrumentRole = InstrumentClassifier.classify(info);

        int width = resolveWidth();
        for (int i = 0; i < MAX_LEVELS; i++) {
            lines[i] = api.registerIndicator(
                    "RL " + (i + 1), GraphType.PRIMARY, Double.NaN, true, true);
            styleLine(lines[i], width);
            slots[i] = new LevelSlot();
        }
        appliedWidth = width;

        Log.info(String.format(Locale.US,
                "Round Levels init alias=%s role=%s pips=%.4f step=%s above=%.0f below=%.0f",
                alias, instrumentRole, pips,
                formatStepForLog(resolveStep()),
                levelsAbove == null ? 10.0 : levelsAbove,
                levelsBelow == null ? 10.0 : levelsBelow));
    }

    @Override
    public void onTimestamp(long t) {
        nowNs = t;
    }

    @Override
    public void onDepth(boolean isBid, int price, int size) {
        if (isBid) {
            if (size > 0) {
                bestBidTick = price;
            } else if (price == bestBidTick) {
                bestBidTick = Integer.MIN_VALUE;
            }
        } else {
            if (size > 0) {
                bestAskTick = price;
            } else if (price == bestAskTick) {
                bestAskTick = Integer.MIN_VALUE;
            }
        }
        int mid = midTick();
        if (mid != Integer.MIN_VALUE && pips > 0) {
            lastMidPts = mid * pips;
        }
    }

    @Override
    public void onTrade(double price, int size, TradeInfo tradeInfo) {
        if (size <= 0) {
            return;
        }
        lastMidPts = PriceTicks.toChartPoints(price, pips);
    }

    @Override
    public long getInterval() {
        return Intervals.INTERVAL_250_MILLISECONDS;
    }

    @Override
    public void onInterval() {
        if (!Double.isFinite(lastMidPts) || !(lastMidPts > 0) || nowNs <= 0) {
            return;
        }
        int width = resolveWidth();
        if (width != appliedWidth) {
            for (Indicator line : lines) {
                styleLine(line, width);
            }
            appliedWidth = width;
        }
        plotLevels(computeLevels(lastMidPts));
    }

    @Override
    public void stop() {
        Log.info("Round Levels stop alias=" + alias + " role=" + instrumentRole);
    }

    private List<Double> computeLevels(double midPts) {
        double step = resolveStep();
        int nAbove = clampCount(levelsAbove);
        int nBelow = clampCount(levelsBelow);
        List<Double> out = new ArrayList<>(nAbove + nBelow);
        if (!(step > 0) || (nAbove <= 0 && nBelow <= 0)) {
            return out;
        }

        // Largest grid level at or below mid.
        double base = Math.floor(midPts / step) * step;
        // Guard float drift onto a clean multiple (e.g. 26100.0000001).
        base = Math.round(base / step) * step;

        for (int i = 0; i < nBelow; i++) {
            out.add(base - i * step);
        }
        for (int i = 1; i <= nAbove; i++) {
            out.add(base + i * step);
        }
        return out;
    }

    private void plotLevels(List<Double> prices) {
        Set<Long> desired = new HashSet<>(prices.size() * 2);
        for (Double px : prices) {
            if (px != null && px > 0 && Double.isFinite(px)) {
                desired.add(priceKey(px));
            }
        }

        for (int i = 0; i < MAX_LEVELS; i++) {
            LevelSlot s = slots[i];
            if (Double.isFinite(s.boundPts) && !desired.contains(priceKey(s.boundPts))) {
                clearSlot(s, lines[i]);
            }
        }

        for (Double px : prices) {
            if (px == null || !(px > 0) || !Double.isFinite(px)) {
                continue;
            }
            if (findSlotForPrice(px) >= 0) {
                continue;
            }
            int free = findFreeSlot();
            if (free < 0) {
                break;
            }
            LevelSlot s = slots[free];
            s.boundPts = px;
            s.plottedPts = Double.NaN;
            s.iconPts = Double.NaN;
            s.breaking = false;
        }

        boolean labels = showLabels == null || showLabels;
        for (int i = 0; i < MAX_LEVELS; i++) {
            LevelSlot s = slots[i];
            if (Double.isFinite(s.boundPts)) {
                plotSlot(lines[i], s, labels);
            } else {
                hideLine(lines[i]);
            }
        }
    }

    private void plotSlot(Indicator ind, LevelSlot s, boolean withIcon) {
        if (ind == null || s == null || !Double.isFinite(s.boundPts) || !(s.boundPts > 0)) {
            hideLine(ind);
            return;
        }
        double chartPts = s.boundPts;
        if (s.breaking) {
            s.breaking = false;
            double axis = toPrimaryAxis(chartPts);
            ind.addPoint(axis);
            s.plottedPts = chartPts;
            if (withIcon) {
                BufferedImage icon = renderPriceIcon(formatPriceLabel(chartPts));
                ind.addIcon(axis, icon, 4, icon.getHeight() / 2);
                s.iconPts = chartPts;
            }
            return;
        }
        if (Double.isFinite(s.plottedPts) && Math.abs(s.plottedPts - chartPts) > 1e-6) {
            ind.addPoint(Double.NaN);
            s.plottedPts = Double.NaN;
            s.iconPts = Double.NaN;
            s.breaking = true;
            return;
        }
        double axis = toPrimaryAxis(chartPts);
        ind.addPoint(axis);
        s.plottedPts = chartPts;
        if (withIcon && (Double.isNaN(s.iconPts) || Math.abs(s.iconPts - chartPts) > 1e-6)) {
            BufferedImage icon = renderPriceIcon(formatPriceLabel(chartPts));
            ind.addIcon(axis, icon, 4, icon.getHeight() / 2);
            s.iconPts = chartPts;
        }
    }

    private double resolveStep() {
        double configured = levelStepPts == null ? 0.0 : levelStepPts;
        if (configured > 0) {
            return configured;
        }
        if ("ES".equals(instrumentRole)) {
            return AUTO_STEP_ES;
        }
        if ("NQ".equals(instrumentRole)) {
            return AUTO_STEP_NQ;
        }
        return AUTO_STEP_OTHER;
    }

    private int resolveWidth() {
        int w = lineWidth == null ? 1 : (int) Math.round(lineWidth);
        return Math.max(1, Math.min(6, w));
    }

    private static int clampCount(Double raw) {
        int n = raw == null ? 10 : (int) Math.round(raw);
        if (n < 0) {
            return 0;
        }
        return Math.min(MAX_EACH_SIDE, n);
    }

    private int midTick() {
        if (bestBidTick == Integer.MIN_VALUE || bestAskTick == Integer.MIN_VALUE) {
            return Integer.MIN_VALUE;
        }
        if (bestAskTick < bestBidTick) {
            return Integer.MIN_VALUE;
        }
        return (bestBidTick + bestAskTick) / 2;
    }

    private double toPrimaryAxis(double chartPts) {
        if (Double.isNaN(chartPts)) {
            return Double.NaN;
        }
        return pips > 0 ? chartPts / pips : chartPts;
    }

    private void styleLine(Indicator ind, int width) {
        if (ind == null) {
            return;
        }
        ind.setColor(COL_LEVEL);
        ind.setWidth(width);
        ind.setRenderPriority(20);
    }

    private static void hideLine(Indicator ind) {
        if (ind != null) {
            ind.addPoint(Double.NaN);
        }
    }

    private static void clearSlot(LevelSlot s, Indicator ind) {
        hideLine(ind);
        s.boundPts = Double.NaN;
        s.plottedPts = Double.NaN;
        s.iconPts = Double.NaN;
        s.breaking = false;
    }

    private static long priceKey(double pts) {
        return Math.round(pts * 4.0); // 0.25 grid
    }

    private int findSlotForPrice(double pts) {
        long key = priceKey(pts);
        for (int i = 0; i < MAX_LEVELS; i++) {
            if (Double.isFinite(slots[i].boundPts) && priceKey(slots[i].boundPts) == key) {
                return i;
            }
        }
        return -1;
    }

    private int findFreeSlot() {
        for (int i = 0; i < MAX_LEVELS; i++) {
            if (!Double.isFinite(slots[i].boundPts)) {
                return i;
            }
        }
        return -1;
    }

    private static String formatPriceLabel(double chartPts) {
        if (Math.abs(chartPts - Math.rint(chartPts)) < 1e-9) {
            return String.format(Locale.US, "%.0f", chartPts);
        }
        return String.format(Locale.US, "%.2f", chartPts);
    }

    private String formatStepForLog(double step) {
        double configured = levelStepPts == null ? 0.0 : levelStepPts;
        if (configured > 0) {
            return String.format(Locale.US, "%.0f", step);
        }
        return String.format(Locale.US, "auto(%.0f)", step);
    }

    private static BufferedImage renderPriceIcon(String text) {
        String key = COL_LEVEL.getRGB() + "|" + text;
        BufferedImage cached = ICON_CACHE.get(key);
        if (cached != null) {
            return cached;
        }
        Font font = new Font(Font.SANS_SERIF, Font.BOLD, 11);
        BufferedImage tmp = new BufferedImage(1, 1, BufferedImage.TYPE_INT_ARGB);
        Graphics2D g0 = tmp.createGraphics();
        g0.setFont(font);
        int w = g0.getFontMetrics().stringWidth(text) + 8;
        int h = g0.getFontMetrics().getHeight() + 4;
        g0.dispose();
        BufferedImage img = new BufferedImage(w, h, BufferedImage.TYPE_INT_ARGB);
        Graphics2D g = img.createGraphics();
        g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON);
        g.setFont(font);
        g.setColor(new Color(0, 0, 0, 150));
        g.fillRoundRect(0, 0, w, h, 6, 6);
        g.setColor(COL_LEVEL);
        g.drawString(text, 4, h - 6);
        g.dispose();
        if (ICON_CACHE.size() < 512) {
            ICON_CACHE.putIfAbsent(key, img);
        }
        return img;
    }
}
