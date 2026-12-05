package com.nautilus.pythonprobe;

import java.lang.reflect.Method;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Host-JVM adapter used by check_home_statistics.py. It invokes the shipped interval aggregator. */
public final class HomeStatisticsCheck {
    public static void main(String[] args) throws Exception {
        String kind = args[0];
        ZoneId zone = ZoneId.of(args[1]);
        LocalDate first = LocalDate.parse(args[2]), last = LocalDate.parse(args[3]);
        int bins = Integer.parseInt(args[4]);
        List<Instant[]> intervals = new ArrayList<>();
        for (int i = 5; i < args.length; i += 2) {
            intervals.add(new Instant[]{Instant.parse(args[i]), Instant.parse(args[i + 1])});
        }
        Method summarize = HomeReadModel.class.getDeclaredMethod("summarize", String.class, LocalDate.class,
                LocalDate.class, ZoneId.class, int.class, Instant.class, Instant.class, List.class);
        summarize.setAccessible(true);
        HomeReadModel.Statistics result = (HomeReadModel.Statistics) summarize.invoke(null, kind, first, last, zone,
                bins, first.atStartOfDay(zone).toInstant(), last.atStartOfDay(zone).toInstant(), intervals);
        System.out.println(Arrays.toString(new double[]{result.seconds, result.days, result.spanSeconds}));
        System.out.println(Arrays.toString(result.bins));
        System.out.println(Arrays.toString(result.segments.stream().mapToInt(List::size).toArray()));
    }
}
