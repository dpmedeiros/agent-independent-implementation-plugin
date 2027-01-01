# Keep only the absolute entries of PYTHONPATH, in order, before Python starts; an unset one stays unset.
if [ -n "${PYTHONPATH+set}" ]; then
    loop_rest=$PYTHONPATH:
    loop_kept=
    while [ -n "$loop_rest" ]; do
        case $loop_rest in /*) loop_kept=$loop_kept${loop_kept:+:}${loop_rest%%:*} ;; esac
        loop_rest=${loop_rest#*:}
    done
    PYTHONPATH=$loop_kept
    [ -n "$PYTHONPATH" ] || unset PYTHONPATH
fi
